from decimal import Decimal
import io
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Prefetch, Q
from django.http import FileResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from django.urls import reverse
from django.views.decorators.http import require_POST

from .constants import ASSIGN_CANCELED
from .models import (
    CauHinhChamThi,
    ChamDiemBaiThi,
    DoiChieuChamDiem,
    GanTokenBaiThi,
    PhienThi,
    PhieuCham,
    PhieuChamChiTiet,
)
from .scoring_rules import ACTION_LABELS, AUTO_GK2, classify_score_difference
from .scoring_utils import parse_smart_score


CANCELLED_ASSIGN_STATUSES = {
    ASSIGN_CANCELED,
    "huy",
    "da_huy",
    "cancelled",
    "canceled",
}
COLLECTED_ASSIGN_STATUSES = {"da_thu", "collected"}
SCORING_GROUPS = {
    "admin",
    "quan_ly_thi",
    "giam_khao",
}
CURRENT_SCORING_CONFIG_SESSION_KEY = "cham_thi_current_config_id"


def _register_pdf_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    normal = getattr(settings, "VIETNAMESE_PDF_FONT_PATH", "")
    bold = getattr(settings, "VIETNAMESE_PDF_BOLD_FONT_PATH", "")
    font_name = "TimesNewRomanVN"
    bold_name = "TimesNewRomanVNBold"

    try:
        if normal and Path(normal).exists():
            pdfmetrics.registerFont(TTFont(font_name, normal))
        else:
            font_name = "Helvetica"

        if bold and Path(bold).exists():
            pdfmetrics.registerFont(TTFont(bold_name, bold))
        else:
            bold_name = "Helvetica-Bold"
    except Exception:
        font_name = "Helvetica"
        bold_name = "Helvetica-Bold"

    return font_name, bold_name


def get_user_role_names(user):
    roles = set()

    if not user or not user.is_authenticated:
        return roles

    roles.update(user.groups.values_list("name", flat=True))

    try:
        can_bo = user.can_bo
    except Exception:
        can_bo = None

    if can_bo:
        vai_tro = getattr(can_bo, "vai_tro", None)
        if vai_tro:
            roles.add(vai_tro)

    return {
        str(role).strip().lower()
        for role in roles
        if str(role).strip()
    }


def in_groups(user, names):
    if not user or not user.is_authenticated:
        return False

    if user.is_superuser:
        return True

    allowed = {
        str(name).strip().lower()
        for name in names
        if str(name).strip()
    }
    return bool(get_user_role_names(user).intersection(allowed))


def is_admin_manager(user):
    return in_groups(user, ["admin", "quan_ly_thi"])


def can_access_scoring(user):
    return in_groups(user, SCORING_GROUPS)


def can_score_lan(user, lan_cham):
    """
    GK1 và GK2 là lượt chấm nghiệp vụ, không phải quyền tài khoản.

    Tài khoản thuộc nhóm ``giam_khao`` được chấm cả lượt 1 và lượt 2.
    Admin/quản lý thi vẫn được phép hỗ trợ hai lượt chấm.
    Lượt 3/phiếu thống nhất giữ quyền cho admin, quản lý thi
    hoặc trưởng hội đồng.
    """
    if not user or not user.is_authenticated:
        return False

    if user.is_superuser:
        return True

    try:
        lan_cham = int(lan_cham)
    except (TypeError, ValueError):
        return False

    if lan_cham in (1, 2):
        return in_groups(
            user,
            ["admin", "quan_ly_thi", "giam_khao"],
        )

    if lan_cham == 3:
        return in_groups(
            user,
            ["admin", "quan_ly_thi", "truong_hoi_dong"],
        )

    return False


def user_display(user):
    if not user:
        return ""

    try:
        full_name = (user.get_full_name() or "").strip()
    except Exception:
        full_name = ""

    return full_name or getattr(user, "username", "") or ""


def fmt_score(value):
    if value in (None, ""):
        return ""

    try:
        number = Decimal(str(value)).quantize(Decimal("0.01"))
        return f"{number:.2f}".rstrip("0").rstrip(".")
    except Exception:
        return str(value)


def find_gan_token_by_qr(qr_text):
    qr_text = str(qr_text or "").strip()
    if not qr_text:
        raise ValueError("Vui lòng quét QR bài thi.")

    gan = (
        GanTokenBaiThi.objects
        .select_related(
            "phien_thi",
            "phien_thi__lop",
            "phien_thi__mon",
            "hoc_vien",
            "token",
        )
        .filter(
            Q(token__qr_link=qr_text)
            | Q(token__token=qr_text)
            | Q(token__public_token=qr_text)
        )
        .exclude(trang_thai__in=CANCELLED_ASSIGN_STATUSES)
        .first()
    )

    if not gan:
        raise ValueError("Không tìm thấy bài thi theo QR đã quét.")

    if getattr(gan, "trang_thai", "") not in COLLECTED_ASSIGN_STATUSES:
        raise ValueError("Chỉ được chấm bài đã thu.")

    return gan


def get_or_create_bai_cham_by_student(gan):
    """Một thí sinh chỉ có một bài chấm dù có nhiều tờ QR."""
    bai = (
        ChamDiemBaiThi.objects
        .select_related(
            "gan_token",
            "gan_token__hoc_vien",
            "phien_thi",
            "token",
        )
        .filter(
            phien_thi=gan.phien_thi,
            gan_token__hoc_vien=gan.hoc_vien,
        )
        .order_by("id")
        .first()
    )

    if bai:
        return bai

    return ChamDiemBaiThi.objects.create(
        gan_token=gan,
        phien_thi=gan.phien_thi,
        token=gan.token,
        trang_thai="chua_cham",
    )


def required_students_count(phien_thi):
    return (
        GanTokenBaiThi.objects
        .filter(
            phien_thi=phien_thi,
            trang_thai__in=COLLECTED_ASSIGN_STATUSES,
        )
        .exclude(trang_thai__in=CANCELLED_ASSIGN_STATUSES)
        .values("hoc_vien_id")
        .distinct()
        .count()
    )


def scored_students_count(phien_thi, lan_cham):
    return (
        PhieuCham.objects
        .filter(
            bai_cham__phien_thi=phien_thi,
            lan_cham=lan_cham,
            trang_thai="da_nop",
        )
        .exclude(
            bai_cham__gan_token__trang_thai__in=CANCELLED_ASSIGN_STATUSES
        )
        .values("bai_cham__gan_token__hoc_vien_id")
        .distinct()
        .count()
    )


def is_lan_full(phien_thi, lan_cham):
    required = required_students_count(phien_thi)
    return required > 0 and scored_students_count(phien_thi, lan_cham) >= required


def get_default_lan_cham(phien_thi):
    """
    GK1 chưa đủ thì mặc định GK1.
    GK1 đủ nhưng GK2 chưa đủ thì mặc định GK2.
    Cả hai đủ thì trả về None.
    """
    required = required_students_count(phien_thi)
    if required <= 0:
        return 1

    scored_gk1 = scored_students_count(phien_thi, 1)
    if scored_gk1 < required:
        return 1

    scored_gk2 = scored_students_count(phien_thi, 2)
    if scored_gk2 < required:
        return 2

    return None


def get_config(phien_thi, lan_cham):
    """Lấy cấu hình mới nhất của một lượt chấm để tương thích các màn hình cũ."""
    return (
        CauHinhChamThi.objects
        .filter(phien_thi=phien_thi, lan_cham=lan_cham)
        .order_by("-is_active", "-created_at", "-id")
        .first()
    )


def get_fixed_question_count(phien_thi):
    """Số câu được cố định ngay từ cấu hình đầu tiên của phiên thi."""
    config = (
        CauHinhChamThi.objects
        .filter(phien_thi=phien_thi)
        .order_by("created_at", "id")
        .first()
    )
    if config:
        return int(config.so_cau)

    phieu = (
        PhieuCham.objects
        .filter(
            bai_cham__phien_thi=phien_thi,
            trang_thai="da_nop",
        )
        .order_by("created_at", "id")
        .first()
    )
    if phieu:
        return int(phieu.so_cau)

    return None


def phieu_for_bai(bai, lan_cham):
    return (
        PhieuCham.objects
        .select_related("nguoi_cham", "cau_hinh")
        .prefetch_related("chi_tiet")
        .filter(
            bai_cham=bai,
            lan_cham=lan_cham,
            trang_thai="da_nop",
        )
        .order_by("-submitted_at", "-id")
        .first()
    )


def scores_from_phieu(phieu):
    if not phieu:
        return {}
    return {int(item.cau_so): item.diem for item in phieu.chi_tiet.all()}


def score_rows(so_cau, phieu=None):
    scores = scores_from_phieu(phieu)
    return [
        {"cau_so": number, "diem": fmt_score(scores.get(number))}
        for number in range(1, int(so_cau) + 1)
    ]


def collect_scores_from_post(request, so_cau):
    rows = []
    total = Decimal("0.00")

    for number in range(1, int(so_cau) + 1):
        raw_value = request.POST.get(f"diem_{number}", "")
        if str(raw_value or "").strip() == "":
            raise ValueError(f"Vui lòng nhập điểm câu {number}.")

        score = parse_smart_score(raw_value)
        rows.append((number, score))
        total += score

    total = total.quantize(Decimal("0.01"))
    if total > Decimal("10.00"):
        raise ValueError("Tổng điểm không được vượt quá 10.")

    return rows, total


def save_or_update_phieu(request, bai, cfg, edit=False):
    lan_cham = int(cfg.lan_cham)
    existing = phieu_for_bai(bai, lan_cham)

    if existing and not edit:
        raise ValueError("Bài thi này đã được chấm. Vui lòng quét bài khác.")

    if existing and existing.is_locked and not is_admin_manager(request.user):
        raise ValueError(
            "Phiếu chấm đã khóa. Chỉ admin Phòng Khảo thí được sửa."
        )

    rows, total = collect_scores_from_post(request, cfg.so_cau)
    note = request.POST.get("ghi_chu", "").strip()

    with transaction.atomic():
        if existing:
            phieu = existing
            phieu.tong_diem = total
            phieu.nguoi_cham = request.user
            phieu.ten_can_bo_cham = cfg.ten_can_bo_cham
            phieu.so_cau = cfg.so_cau
            phieu.ghi_chu = note
            phieu.submitted_at = timezone.now()
            phieu.cau_hinh = cfg
            phieu.save(
                update_fields=[
                    "tong_diem",
                    "nguoi_cham",
                    "ten_can_bo_cham",
                    "so_cau",
                    "ghi_chu",
                    "submitted_at",
                    "cau_hinh",
                ]
            )
            phieu.chi_tiet.all().delete()
        else:
            phieu = PhieuCham.objects.create(
                bai_cham=bai,
                cau_hinh=cfg,
                lan_cham=lan_cham,
                nguoi_cham=request.user,
                ten_can_bo_cham=cfg.ten_can_bo_cham,
                so_cau=cfg.so_cau,
                tong_diem=total,
                trang_thai="da_nop",
                submitted_at=timezone.now(),
                ghi_chu=note,
            )

        PhieuChamChiTiet.objects.bulk_create(
            [
                PhieuChamChiTiet(
                    phieu_cham=phieu,
                    cau_so=number,
                    diem=score,
                )
                for number, score in rows
            ]
        )

        if lan_cham == 1:
            bai.trang_thai = "da_cham_gk1"
        elif lan_cham == 2:
            bai.trang_thai = "da_cham_gk2"
        else:
            bai.trang_thai = "hoan_tat"
            bai.diem_chinh_thuc = total

        update_fields = ["trang_thai", "updated_at"]
        if lan_cham == 3:
            update_fields.append("diem_chinh_thuc")
        bai.save(update_fields=update_fields)

    return phieu


def get_current_scoring_config(request):
    config_id = request.session.get(CURRENT_SCORING_CONFIG_SESSION_KEY)
    if not config_id:
        return None

    try:
        config_id = int(config_id)
    except (TypeError, ValueError):
        request.session.pop(CURRENT_SCORING_CONFIG_SESSION_KEY, None)
        request.session.modified = True
        return None

    config = (
        CauHinhChamThi.objects
        .select_related(
            "phien_thi",
            "phien_thi__lop",
            "phien_thi__mon",
            "created_by",
        )
        .filter(pk=config_id, is_active=True, is_locked=False)
        .first()
    )

    if not config:
        request.session.pop(CURRENT_SCORING_CONFIG_SESSION_KEY, None)
        request.session.modified = True

    return config


def set_current_scoring_config(request, config):
    request.session[CURRENT_SCORING_CONFIG_SESSION_KEY] = int(config.pk)
    request.session.modified = True


def clear_current_scoring_config(request):
    request.session.pop(CURRENT_SCORING_CONFIG_SESSION_KEY, None)
    request.session.modified = True


def check_lan2_allowed(phien_thi):
    if not is_lan_full(phien_thi, 1):
        required = required_students_count(phien_thi)
        scored = scored_students_count(phien_thi, 1)
        raise ValueError(
            f"GK1 chưa chấm đủ bài. Đã chấm {scored}/{required} thí sinh."
        )


def create_scoring_config(request, gan):
    if get_current_scoring_config(request):
        raise ValueError(
            "Đang có một phiên chấm hoạt động. Hãy kết thúc phiên chấm hiện tại trước."
        )

    ten_can_bo = request.POST.get("ten_can_bo_cham", "").strip()
    if not ten_can_bo:
        raise ValueError("Vui lòng nhập tên cán bộ chấm thi.")

    try:
        lan_cham = int(request.POST.get("lan_cham", ""))
    except (TypeError, ValueError):
        raise ValueError("Vai trò chấm không hợp lệ.")

    if lan_cham not in (1, 2):
        raise ValueError("Vai trò chấm chỉ được là GK1 hoặc GK2.")

    if not can_score_lan(request.user, lan_cham):
        raise ValueError("Tài khoản không có quyền chấm thi.")

    with transaction.atomic():
        phien_thi = (
            PhienThi.objects
            .select_for_update()
            .select_related("lop", "mon")
            .get(pk=gan.phien_thi_id)
        )

        if lan_cham == 1 and is_lan_full(phien_thi, 1):
            raise ValueError("GK1 đã chấm đủ toàn bộ bài. Hãy chuyển sang GK2.")

        if lan_cham == 2:
            check_lan2_allowed(phien_thi)
            if is_lan_full(phien_thi, 2):
                raise ValueError("GK2 đã chấm đủ toàn bộ bài của phiên thi này.")

        active_config = (
            CauHinhChamThi.objects
            .select_related("created_by")
            .filter(
                phien_thi=phien_thi,
                is_active=True,
                is_locked=False,
            )
            .order_by("-created_at", "-id")
            .first()
        )

        if active_config:
            # Chính cán bộ cũ quay lại sau khi reload:
            # dùng lại cấu hình cũ thay vì tạo ca mới.
            if active_config.created_by_id == request.user.id:
                set_current_scoring_config(
                    request,
                    active_config,
                )

                messages.info(
                    request,
                    (
                        f"Đã khôi phục ca chấm GK{active_config.lan_cham} "
                        f"của {active_config.ten_can_bo_cham}."
                    ),
                )

                return active_config

            raise ValueError(
                f"Đang có ca chấm GK{active_config.lan_cham} hoạt động của "
                f"{active_config.ten_can_bo_cham}. "
                "Cán bộ đó cần bấm “Kết thúc phiên chấm” "
                "trước khi bàn giao cho cán bộ khác."
            )

        fixed_so_cau = get_fixed_question_count(phien_thi)
        if fixed_so_cau:
            so_cau = fixed_so_cau
        else:
            try:
                so_cau = int(request.POST.get("so_cau", 2))
            except (TypeError, ValueError):
                so_cau = 2

            if so_cau not in (2, 3, 4, 5):
                raise ValueError("Số câu hỏi chỉ được chọn 2, 3, 4 hoặc 5.")

        config = CauHinhChamThi.objects.create(
            phien_thi=phien_thi,
            lan_cham=lan_cham,
            ten_can_bo_cham=ten_can_bo,
            so_cau=so_cau,
            created_by=request.user,
            is_active=True,
            is_completed=False,
            is_locked=False,
        )

    set_current_scoring_config(request, config)
    return config


def end_scoring_config(request, config, note=""):
    if not config:
        raise ValueError("Không có phiên chấm đang hoạt động.")

    now = timezone.now()
    required = required_students_count(config.phien_thi)
    scored = scored_students_count(config.phien_thi, config.lan_cham)
    completed = required > 0 and scored >= required

    config.is_active = False
    config.ended_at = now
    config.ended_by = request.user
    config.ghi_chu_ket_thuc = str(note or "").strip()
    config.is_completed = completed
    config.completed_at = now if completed else None
    config.save(
        update_fields=[
            "is_active",
            "ended_at",
            "ended_by",
            "ghi_chu_ket_thuc",
            "is_completed",
            "completed_at",
            "updated_at",
        ]
    )
    clear_current_scoring_config(request)
    return scored, required


def build_progress_context(phien_thi):
    required = required_students_count(phien_thi)
    scored_gk1 = scored_students_count(phien_thi, 1)
    scored_gk2 = scored_students_count(phien_thi, 2)
    return {
        "required": required,
        "scored_gk1": scored_gk1,
        "scored_gk2": scored_gk2,
        "gk1_full": required > 0 and scored_gk1 >= required,
        "gk2_full": required > 0 and scored_gk2 >= required,
    }


def render_scan(request, **context):
    config = context.get("config") or get_current_scoring_config(request)
    phien_thi = (
        context.get("pt")
        or context.get("phien_thi")
        or (config.phien_thi if config else None)
    )

    context.setdefault("role_title", "Chấm thi")
    context.setdefault(
        "mode",
        request.GET.get("mode") or request.POST.get("mode") or "",
    )
    context["config"] = config
    context["current_config"] = config

    if config:
        context["lan_cham"] = int(config.lan_cham)
        context["pt"] = config.phien_thi
        context["phien_thi"] = config.phien_thi
        phien_thi = config.phien_thi

    if phien_thi:
        context["pt"] = phien_thi
        context["phien_thi"] = phien_thi
        context.update(
            {
                key: value
                for key, value in build_progress_context(phien_thi).items()
                if key not in context
            }
        )

        lan_cham = context.get("lan_cham")
        context["has_phieu_cham"] = bool(
            lan_cham
            and PhieuCham.objects.filter(
                bai_cham__phien_thi=phien_thi,
                lan_cham=lan_cham,
                trang_thai="da_nop",
            ).exists()
        )
    else:
        context.setdefault("has_phieu_cham", False)

    edit_request = get_edit_request(request)
    context["edit_request"] = edit_request
    context["is_edit_waiting_scan"] = bool(
        edit_request and not context.get("scoring")
    )

    if edit_request:
        context["edit_phien_thi"] = (
            PhienThi.objects
            .select_related("lop", "mon")
            .filter(pk=edit_request["phien_thi_id"])
            .first()
        )

    return render(
        request,
        "exam_token/cham_diem_workflow_scan.html",
        context,
    )


def render_pending_config(request, gan, qr_text):
    phien_thi = gan.phien_thi
    progress = build_progress_context(phien_thi)
    suggested_lan = get_default_lan_cham(phien_thi)
    fixed_so_cau = get_fixed_question_count(phien_thi)

    if suggested_lan is None:
        return render_scan(
            request,
            pt=phien_thi,
            phien_thi=phien_thi,
            all_scoring_completed=True,
            qr_link=qr_text,
            **progress,
        )

    blocking_active_config = (
        CauHinhChamThi.objects
        .select_related("created_by")
        .filter(
            phien_thi=phien_thi,
            is_active=True,
        )
        .order_by("-created_at", "-id")
        .first()
    )

    allow_lan1 = (
        not blocking_active_config
        and can_score_lan(request.user, 1)
        and not progress["gk1_full"]
    )
    allow_lan2 = (
        not blocking_active_config
        and can_score_lan(request.user, 2)
        and progress["gk1_full"]
        and not progress["gk2_full"]
    )

    selected_lan = request.POST.get("lan_cham") or suggested_lan
    try:
        selected_lan = int(selected_lan)
    except (TypeError, ValueError):
        selected_lan = suggested_lan

    if selected_lan == 1 and not allow_lan1:
        selected_lan = 2 if allow_lan2 else suggested_lan
    elif selected_lan == 2 and not allow_lan2:
        selected_lan = 1 if allow_lan1 else suggested_lan
    
    return render_scan(
        request,
        pending_config=True,
        pt=phien_thi,
        phien_thi=phien_thi,
        qr_link=qr_text,
        default_lan_cham=suggested_lan,
        selected_lan_cham=selected_lan,
        fixed_so_cau=fixed_so_cau,
        allow_lan1=allow_lan1,
        allow_lan2=allow_lan2,
        has_available_role=(allow_lan1 or allow_lan2),
        blocking_active_config=blocking_active_config,
        submitted_ten_can_bo=request.POST.get("ten_can_bo_cham", ""),
        **progress,
    )


def render_scoring_form(
    request,
    gan,
    config,
    qr_text,
    force_mode=None,
):
    phien_thi = gan.phien_thi

    if config.phien_thi_id != phien_thi.pk:
        raise ValueError(
            "Bài thi không thuộc phiên chấm hiện tại."
        )

    if int(config.lan_cham) == 2:
        check_lan2_allowed(phien_thi)

    bai = get_or_create_bai_cham_by_student(gan)
    existing = phieu_for_bai(
        bai,
        config.lan_cham,
    )

    mode = (
        force_mode
        or request.POST.get("mode")
        or request.GET.get("mode")
        or ""
    ).strip()

    if existing and mode != "edit":
        messages.error(
            request,
            "Bài thi này đã được chấm. Vui lòng quét bài khác.",
        )
        return render_scan(
            request,
            config=config,
        )

    if (
        existing
        and existing.is_locked
        and not is_admin_manager(request.user)
    ):
        messages.error(
            request,
            "Phiếu chấm đã khóa. "
            "Muốn sửa điểm cần tài khoản admin hoặc quản lý thi.",
        )
        return render_scan(
            request,
            config=config,
        )

    phieu_gk1 = (
        phieu_for_bai(bai, 1)
        if int(config.lan_cham) == 2
        else None
    )

    if int(config.lan_cham) == 2 and not phieu_gk1:
        raise ValueError(
            "Bài thi này chưa có phiếu GK1 nên chưa thể chấm GK2."
        )

    return render_scan(
        request,
        config=config,
        scoring=True,
        pt=phien_thi,
        phien_thi=phien_thi,
        lan_cham=int(config.lan_cham),
        bai_cham=bai,
        gan=gan,
        qr_link=qr_text,
        score_rows=score_rows(
            config.so_cau,
            existing,
        ),
        existing_phieu=existing,
        phieu_gk1=phieu_gk1,
        phieu_gk1_rows=score_rows(
            config.so_cau,
            phieu_gk1,
        ),
        mode=mode,
    )


def handle_scan(request,allow_switch=False,):
    qr_text = request.POST.get("qr_link","",).strip()

    gan = find_gan_token_by_qr(qr_text)
    phien_thi = gan.phien_thi

    edit_request = get_edit_request(request)

    # Đang ở chế độ sửa từ phiếu tổng hợp.
    if edit_request:
        if (
            phien_thi.pk
            != edit_request["phien_thi_id"]
        ):
            raise ValueError(
                "QR vừa quét không thuộc phiên thi đang sửa."
            )

        lan_cham = int(
            edit_request["lan_cham"]
        )

        bai = get_or_create_bai_cham_by_student(
            gan
        )

        phieu = phieu_for_bai(
            bai,
            lan_cham,
        )

        if not phieu:
            raise ValueError(
                f"Bài vừa quét chưa có phiếu chấm lần {lan_cham}."
            )

        if (
            phieu.is_locked
            and not is_admin_manager(request.user)
        ):
            raise ValueError(
                "Phiếu đã khóa. "
                "Chỉ admin hoặc quản lý thi được sửa."
            )

        config = (
            phieu.cau_hinh
            or get_config(
                phien_thi,
                lan_cham,
            )
        )

        if not config:
            raise ValueError(
                "Không tìm thấy cấu hình của phiếu cần sửa."
            )

        return render_scoring_form(
            request=request,
            gan=gan,
            config=config,
            qr_text=qr_text,
            force_mode="edit",
        )

    # Logic chấm bình thường giữ nguyên.
    config = get_current_scoring_config(
        request
    )

    if not config:
        config = restore_own_active_scoring_config(
            request,
            phien_thi,
        )

        if config:
            messages.info(
                request,
                (
                    f"Đã khôi phục ca chấm "
                    f"GK{config.lan_cham} của "
                    f"{config.ten_can_bo_cham}."
                ),
            )

    if (
        config
        and config.phien_thi_id
        != phien_thi.pk
    ):
        if not allow_switch:
            return render_scan(
                request,
                config=config,
                need_confirm_switch=True,
                old_pt=config.phien_thi,
                new_pt=phien_thi,
                qr_link=qr_text,
            )

        end_scoring_config(
            request,
            config,
            note=(
                "Tự động kết thúc do chuyển "
                "sang phiên thi khác."
            ),
        )

        config = None

    if not config:
        return render_pending_config(
            request,
            gan,
            qr_text,
        )

    return render_scoring_form(
        request,
        gan,
        config,
        qr_text,
    )

@login_required
def cham_thi(request):
    if not can_access_scoring(request.user):
        return HttpResponseForbidden("Bạn không có quyền chấm thi.")

    if request.method == "POST":
        action = request.POST.get("action", "").strip()

        try:
            if action == "scan":
                return handle_scan(request)

            if action == "confirm_switch":
                return handle_scan(request, allow_switch=True)

            if action == "cancel_switch":
                messages.info(request, "Đã hủy chuyển sang lớp/môn khác.")
                return redirect("cham_thi")

            if action == "save_config_then_scan":
                qr_text = request.POST.get("qr_link", "").strip()
                gan = find_gan_token_by_qr(qr_text)
                config = create_scoring_config(request, gan)
                messages.success(
                    request,
                    f"Đã bắt đầu phiên chấm GK{config.lan_cham} - {config.ten_can_bo_cham}.",
                )
                return render_scoring_form(request, gan, config, qr_text)

            if action == "submit_score":
                qr_text = request.POST.get(
                    "qr_link",
                    "",
                ).strip()

                gan = find_gan_token_by_qr(
                    qr_text
                )

                bai = get_or_create_bai_cham_by_student(
                    gan
                )

                mode = request.POST.get(
                    "mode",
                    "",
                ).strip()

                # Lưu phiếu ở chế độ sửa.
                if mode == "edit":
                    edit_request = get_edit_request(
                        request
                    )

                    if not edit_request:
                        raise ValueError(
                            "Chế độ sửa điểm đã hết hiệu lực. "
                            "Vui lòng quay lại phiếu tổng hợp."
                        )

                    if (
                        gan.phien_thi_id
                        != edit_request["phien_thi_id"]
                    ):
                        raise ValueError(
                            "Bài vừa quét không thuộc phiên thi đang sửa."
                        )

                    lan_cham = int(
                        edit_request["lan_cham"]
                    )

                    phieu = phieu_for_bai(
                        bai,
                        lan_cham,
                    )

                    if not phieu:
                        raise ValueError(
                            f"Không tìm thấy phiếu chấm lần {lan_cham}."
                        )

                    config = (
                        phieu.cau_hinh
                        or get_config(
                            bai.phien_thi,
                            lan_cham,
                        )
                    )

                    if not config:
                        raise ValueError(
                            "Không tìm thấy cấu hình phiếu chấm."
                        )

                    save_or_update_phieu(
                        request=request,
                        bai=bai,
                        cfg=config,
                        edit=True,
                    )

                    clear_edit_request(request)

                    messages.success(
                        request,
                        f"Đã sửa phiếu chấm lần {lan_cham}.",
                    )

                    return redirect(
                        "cham_diem_tong_hop_can_bo",
                        lan_cham=lan_cham,
                        phien_thi_id=bai.phien_thi_id,
                    )

                # Lưu phiếu chấm mới.
                config = get_current_scoring_config(
                    request
                )

                if not config:
                    raise ValueError(
                        "Phiên chấm đã kết thúc hoặc chưa được cấu hình. "
                        "Vui lòng quét lại QR."
                    )

                if (
                    gan.phien_thi_id
                    != config.phien_thi_id
                ):
                    raise ValueError(
                        "Bài thi không thuộc phiên chấm hiện tại."
                    )

                if int(config.lan_cham) == 2:
                    check_lan2_allowed(
                        gan.phien_thi
                    )

                save_or_update_phieu(
                    request=request,
                    bai=bai,
                    cfg=config,
                    edit=False,
                )

                messages.success(
                    request,
                    "Đã lưu phiếu chấm.",
                )

                return redirect("cham_thi")


            if action == "end_config":
                config = get_current_scoring_config(request)
                scored, required = end_scoring_config(
                    request,
                    config,
                    note=request.POST.get("ghi_chu_ket_thuc", ""),
                )
                messages.success(
                    request,
                    f"Đã kết thúc phiên chấm. Tiến độ hiện tại: {scored}/{required} thí sinh.",
                )
                return redirect("cham_thi")
            
            if action == "cancel_edit":
                edit_request = get_edit_request(request)
                clear_edit_request(request)

                messages.info(request, "Đã hủy chế độ sửa điểm.")

                if edit_request:
                    return redirect(
                        "cham_diem_tong_hop_can_bo",
                        lan_cham=edit_request["lan_cham"],
                        phien_thi_id=edit_request["phien_thi_id"],
                    )

                return redirect("cham_thi")

            raise ValueError("Thao tác chấm điểm không hợp lệ.")

        except Exception as exc:
            messages.error(request, str(exc))

            if action == "save_config_then_scan":
                try:
                    qr_text = request.POST.get("qr_link", "").strip()
                    gan = find_gan_token_by_qr(qr_text)
                    return render_pending_config(request, gan, qr_text)
                except Exception:
                    pass

    return render_scan(request)


@login_required
def cham_diem_gk1(request):
    """Giữ URL cũ để không làm hỏng bookmark, nhưng chuyển về menu chấm thi chung."""
    return redirect("cham_thi")


@login_required
def cham_diem_gk2(request):
    """Giữ URL cũ để không làm hỏng bookmark, nhưng chuyển về menu chấm thi chung."""
    return redirect("cham_thi")


def cham_diem_scan_workflow(request, lan_cham=None):
    """Hàm tương thích với code cũ; không còn tách riêng GK1 và GK2."""
    return redirect("cham_thi")


@login_required
def cham_diem_tong_hop_can_bo(request, lan_cham, phien_thi_id):
    # if not can_score_lan(request.user, lan_cham):
    #     return HttpResponseForbidden("Bạn không có quyền xem phiếu tổng hợp lượt này.")
    pt = get_object_or_404(PhienThi.objects.select_related("lop", "mon"), pk=phien_thi_id)
    cfg = get_config(pt, lan_cham)
    if request.method == "POST" and request.POST.get("action") == "finish":
        configs = CauHinhChamThi.objects.filter(
            phien_thi=pt,
            lan_cham=lan_cham,
        )
        if not configs.exists():
            messages.error(request, "Chưa có cấu hình phiên chấm.")
            return redirect(
                "cham_diem_tong_hop_can_bo",
                lan_cham=lan_cham,
                phien_thi_id=pt.pk,
            )

        now = timezone.now()
        configs.update(
            is_active=False,
            is_completed=True,
            completed_at=now,
            is_locked=True,
            locked_at=now,
        )
        PhieuCham.objects.filter(
            bai_cham__phien_thi=pt,
            lan_cham=lan_cham,
            trang_thai="da_nop",
        ).update(is_locked=True, locked_at=now)

        current_config = get_current_scoring_config(request)
        if (
            current_config
            and current_config.phien_thi_id == pt.pk
            and int(current_config.lan_cham) == int(lan_cham)
        ):
            clear_current_scoring_config(request)

        messages.success(
            request,
            "Đã hoàn thành lượt chấm. Tất cả ca chấm và phiếu đã nhập đã được khóa.",
        )
        return redirect(
            "cham_diem_tong_hop_can_bo",
            lan_cham=lan_cham,
            phien_thi_id=pt.pk,
        )
    required = required_students_count(pt)
    scored = scored_students_count(pt, lan_cham)
    is_full = required > 0 and scored >= required
    phieus = (
        PhieuCham.objects.select_related("bai_cham", "bai_cham__gan_token", "bai_cham__gan_token__hoc_vien", "bai_cham__token", "nguoi_cham")
        .prefetch_related("chi_tiet")
        .filter(bai_cham__phien_thi=pt, lan_cham=lan_cham, trang_thai="da_nop")
        .order_by("bai_cham__gan_token__hoc_vien__so_bao_danh", "id")
    )
    rows = []
    for p in phieus:
        rows.append({"phieu": p, "bai": p.bai_cham, "token_id": getattr(p.bai_cham.token, "id", "") if p.bai_cham and p.bai_cham.token_id else "", "scores": scores_from_phieu(p), "total": p.tong_diem})
    so_cau = int(cfg.so_cau if cfg else 2)
    return render(request, "exam_token/cham_diem_tong_hop_can_bo.html", {"pt": pt, "config": cfg, "lan_cham": lan_cham, "role_title": "Cán bộ chấm thi 1" if lan_cham == 1 else "Cán bộ chấm thi 2", "required": required, "scored": scored, "is_full": is_full, "rows": rows, "cau_range": range(1, so_cau + 1), "can_compare": (lan_cham == 2 and is_full)})


@login_required
def phieu_cham_can_bo_pdf(request, lan_cham, phien_thi_id):
    import io
    import math
    from datetime import date, datetime

    from django.http import FileResponse, HttpResponseForbidden
    from django.shortcuts import get_object_or_404

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfgen import canvas

    if not can_score_lan(request.user, lan_cham):
        return HttpResponseForbidden("Bạn không có quyền in phiếu.")

    pt = get_object_or_404(
        PhienThi.objects.select_related("lop", "mon"),
        pk=phien_thi_id,
    )

    cfg = get_config(pt, lan_cham)

    phieus = list(
        PhieuCham.objects
        .select_related(
            "bai_cham",
            "bai_cham__token",
            "bai_cham__gan_token",
            "bai_cham__gan_token__hoc_vien",
        )
        .prefetch_related("chi_tiet")
        .filter(
            bai_cham__phien_thi=pt,
            lan_cham=lan_cham,
            trang_thai="da_nop",
        )
        .order_by(
            "bai_cham__gan_token__hoc_vien__so_bao_danh",
            "id",
        )
    )

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)

    page_width, page_height = A4

    # Dùng hàm đăng ký font hiện có của project.
    font, bold = _register_pdf_fonts()

    left_margin = 12 * mm
    right_margin = 12 * mm
    table_width = page_width - left_margin - right_margin

    row_height = 7 * mm

    # Số câu lấy từ cấu hình phiên chấm.
    so_cau = getattr(cfg, "so_cau", 2) if cfg else 2

    try:
        so_cau = int(so_cau)
    except (TypeError, ValueError):
        so_cau = 2

    # Hỗ trợ từ 2 đến 5 câu.
    so_cau = max(2, min(so_cau, 5))

    ten_mon = ""
    if pt.mon:
        ten_mon = (
            getattr(pt.mon, "ten_mon", "")
            or getattr(pt.mon, "ten", "")
            or str(pt.mon)
        )

    ten_lop = ""
    if pt.lop:
        ten_lop = (
            getattr(pt.lop, "ten_lop", "")
            or getattr(pt.lop, "ten", "")
            or str(pt.lop)
        )

    ngay_thi = (
        getattr(pt, "ngay_thi", None)
        or getattr(pt, "ngay", None)
        or getattr(pt, "created_at", None)
    )

    if isinstance(ngay_thi, datetime):
        ngay_thi = ngay_thi.date()

    if isinstance(ngay_thi, date):
        ngay_thi_text = ngay_thi.strftime("%d/%m/%Y")
    else:
        ngay_thi_text = str(ngay_thi or "")

    ten_can_bo = ""
    if cfg:
        ten_can_bo = (cfg.ten_can_bo_cham or "").strip()

    # ------------------------------------------------------------------
    # Các hàm hỗ trợ
    # ------------------------------------------------------------------

    def fit_text(text, max_width, font_name, font_size):
        value = str(text or "").strip()

        if pdfmetrics.stringWidth(
            value,
            font_name,
            font_size,
        ) <= max_width:
            return value

        suffix = "..."

        while value:
            candidate = value + suffix

            if pdfmetrics.stringWidth(
                candidate,
                font_name,
                font_size,
            ) <= max_width:
                return candidate

            value = value[:-1]

        return ""

    def draw_centered(
        text,
        x,
        y,
        width,
        height,
        font_name=None,
        font_size=9,
    ):
        font_name = font_name or font

        value = fit_text(
            text,
            width - 2 * mm,
            font_name,
            font_size,
        )

        c.setFont(font_name, font_size)

        c.drawCentredString(
            x + width / 2,
            y + height / 2 - font_size * 0.35,
            value,
        )

    def draw_left(
        text,
        x,
        y,
        width,
        height,
        font_name=None,
        font_size=9,
    ):
        font_name = font_name or font

        value = fit_text(
            text,
            width - 3 * mm,
            font_name,
            font_size,
        )

        c.setFont(font_name, font_size)

        c.drawString(
            x + 1.5 * mm,
            y + height / 2 - font_size * 0.35,
            value,
        )

    def draw_info_field(
        label,
        value,
        x_start,
        x_end,
        y,
        label_font=None,
        label_size=11,
        value_font=None,
        value_size=10.5,
    ):       

        label_font = label_font or bold
        value_font = value_font or font

        value = str(value or "").strip()

        # Vẽ nhãn
        c.setFont(label_font, label_size)
        c.drawString(x_start, y, label)

        label_width = pdfmetrics.stringWidth(
            label,
            label_font,
            label_size,
        )

        value_x = x_start + label_width + 2 * mm
        line_y = y - 1.2 * mm

        # Vẽ dòng chấm
        c.saveState()
        c.setLineWidth(0.5)
        c.setDash(1, 1.5)
        c.line(
            value_x,
            line_y,
            x_end,
            line_y,
        )
        c.restoreState()

        if not value:
            return

        # Cắt ngắn nội dung nếu quá dài
        value_text = fit_text(
            value,
            x_end - value_x - 2 * mm,
            value_font,
            value_size,
        )

        text_width = pdfmetrics.stringWidth(
            value_text,
            value_font,
            value_size,
        )

        # Che dòng chấm phía sau phần chữ
        c.saveState()
        c.setFillColorRGB(1, 1, 1)
        c.rect(
            value_x + 0.5 * mm,
            y - 2.2 * mm,
            text_width + 2 * mm,
            5 * mm,
            stroke=0,
            fill=1,
        )
        c.restoreState()

        # Vẽ giá trị
        c.setFont(value_font, value_size)
        c.drawString(
            value_x + 1 * mm,
            y,
            value_text,
        )

    ma_mon = ""
    if pt.mon:
        ma_mon = (
            getattr(pt.mon, "ma_mon", "")
            or getattr(pt.mon, "ma_mon_hoc", "")
            or ""
        )

    def draw_page_header():   
        top_y = page_height - 17 * mm

        # ============================================================
        # KHỐI CƠ QUAN BÊN TRÁI
        # ============================================================

        left_center = 52 * mm

        c.setFont(font, 12)
        c.drawCentredString(
            left_center,
            top_y,
            "BỘ CÔNG AN",
        )

        c.setFont(bold, 12)
        c.drawCentredString(
            left_center,
            top_y - 6 * mm,
            "TRƯỜNG ĐẠI HỌC CSND",
        )

        c.setLineWidth(0.6)
        c.line(
            30 * mm,
            top_y - 7.5 * mm,
            74 * mm,
            top_y - 7.5 * mm,
        )

        # ============================================================
        # KHỐI QUỐC HIỆU BÊN PHẢI
        # ============================================================

        right_center = 144 * mm

        c.setFont(bold, 12)
        c.drawCentredString(
            right_center,
            top_y,
            "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM",
        )

        c.setFont(bold, 11)
        c.drawCentredString(
            right_center,
            top_y - 6 * mm,
            "Độc lập - Tự do - Hạnh phúc",
        )

        c.setLineWidth(0.6)
        c.line(
            121 * mm,
            top_y - 7.5 * mm,
            167 * mm,
            top_y - 7.5 * mm,
        )

        # ============================================================
        # TÊN PHIẾU
        # ============================================================

        title_y = top_y - 19 * mm

        c.setFont(bold, 15)
        c.drawCentredString(
            page_width / 2,
            title_y,
            "PHIẾU CHẤM THI",
        )

        # Dòng cán bộ chấm thi lần...
        subtitle_y = title_y - 6 * mm

        c.setFont(font, 11)
        c.drawCentredString(
            page_width / 2,
            subtitle_y,
            f"(Cán bộ chấm thi lần {lan_cham})",
        )

        # ============================================================
        # THÔNG TIN MÔN, MÃ MÔN, LỚP, TÚI
        # ============================================================

        first_info_y = subtitle_y - 9 * mm

        # Dòng 1: Tên môn chấm - Mã môn
        draw_info_field(
            label="Tên môn chấm:",
            value=ten_mon,
            x_start=left_margin,
            x_end=142 * mm,
            y=first_info_y,
        )

        draw_info_field(
            label="Mã môn:",
            value=ma_mon,
            x_start=144 * mm,
            x_end=page_width - right_margin,
            y=first_info_y,
        )

        # Dòng 2: Tên lớp - Túi số
        second_info_y = first_info_y - 8 * mm

        draw_info_field(
            label="Tên lớp:",
            value=ten_lop,
            x_start=left_margin,
            x_end=142 * mm,
            y=second_info_y,
        )

        draw_info_field(
            label="Túi số:",
            value="",
            x_start=144 * mm,
            x_end=page_width - right_margin,
            y=second_info_y,
        )

        # Vị trí bắt đầu của bảng
        return second_info_y - 6 * mm

    # ------------------------------------------------------------------
    # Độ rộng cột
    # ------------------------------------------------------------------

    stt_width = 14 * mm
    id_width = 34 * mm
    total_width = 25 * mm
    note_width = 42 * mm

    question_group_width = (
        table_width
        - stt_width
        - id_width
        - total_width
        - note_width
    )

    question_width = question_group_width / so_cau

    def draw_table_header(table_top):
        """
        Vẽ tiêu đề bảng hai tầng.
        """

        first_header_height = 8 * mm
        second_header_height = 7 * mm
        full_header_height = first_header_height + second_header_height

        bottom_y = table_top - full_header_height

        x = left_margin

        c.setLineWidth(0.5)

        # STT
        c.rect(
            x,
            bottom_y,
            stt_width,
            full_header_height,
        )

        draw_centered(
            "STT",
            x,
            bottom_y,
            stt_width,
            full_header_height,
            bold,
            12,
        )

        x += stt_width

        # ID bài thi
        c.rect(
            x,
            bottom_y,
            id_width,
            full_header_height,
        )

        draw_centered(
            "ID bài thi",
            x,
            bottom_y,
            id_width,
            full_header_height,
            bold,
            12,
        )

        x += id_width

        # Nhóm câu
        c.rect(
            x,
            table_top - first_header_height,
            question_group_width,
            first_header_height,
        )

        draw_centered(
            "Câu",
            x,
            table_top - first_header_height,
            question_group_width,
            first_header_height,
            bold,
            12,
        )

        for cau_so in range(1, so_cau + 1):
            c.rect(
                x,
                bottom_y,
                question_width,
                second_header_height,
            )

            draw_centered(
                cau_so,
                x,
                bottom_y,
                question_width,
                second_header_height,
                font,
                12,
            )

            x += question_width

        # Tổng điểm
        c.rect(
            x,
            bottom_y,
            total_width,
            full_header_height,
        )

        draw_centered(
            "Điểm",
            x,
            bottom_y,
            total_width,
            full_header_height,
            bold,
            12,
        )

        x += total_width

        # Ghi chú
        c.rect(
            x,
            bottom_y,
            note_width,
            full_header_height,
        )

        draw_centered(
            "Nhận xét",
            x,
            bottom_y,
            note_width,
            full_header_height,
            bold,
            12,
        )

        return bottom_y

    def get_bai_thi_id(phieu):
        bai_cham = getattr(phieu, "bai_cham", None)

        if not bai_cham:
            return ""

        token_id = getattr(bai_cham, "token_id", None)

        if token_id:
            return token_id

        token = getattr(bai_cham, "token", None)

        if token:
            return getattr(token, "id", "") or ""

        gan_token = getattr(bai_cham, "gan_token", None)

        if gan_token:
            return (
                getattr(gan_token, "token_id", None)
                or getattr(gan_token, "id", "")
                or ""
            )

        return ""

    def get_question_scores(phieu):
        result = {}

        try:
            details = phieu.chi_tiet.all()
        except Exception:
            details = []

        for detail in details:
            cau_so = (
                getattr(detail, "cau_so", None)
                or getattr(detail, "so_cau", None)
            )

            diem = getattr(detail, "diem", None)

            if diem is None:
                diem = getattr(detail, "diem_cau", None)

            try:
                cau_so = int(cau_so)
            except (TypeError, ValueError):
                continue

            result[cau_so] = fmt_score(diem)

        return result

    def draw_data_row(row_top, stt, phieu=None):
        row_bottom = row_top - row_height
        x = left_margin

        scores = get_question_scores(phieu) if phieu else {}

        # STT
        c.rect(
            x,
            row_bottom,
            stt_width,
            row_height,
        )

        draw_centered(
            stt,
            x,
            row_bottom,
            stt_width,
            row_height,
            font,
            12,
        )

        x += stt_width

        # ID bài thi
        c.rect(
            x,
            row_bottom,
            id_width,
            row_height,
        )

        draw_centered(
            get_bai_thi_id(phieu) if phieu else "",
            x,
            row_bottom,
            id_width,
            row_height,
            font,
            12,
        )

        x += id_width

        # Điểm từng câu
        for cau_so in range(1, so_cau + 1):
            c.rect(
                x,
                row_bottom,
                question_width,
                row_height,
            )

            draw_centered(
                scores.get(cau_so, ""),
                x,
                row_bottom,
                question_width,
                row_height,
                font,
                12,
            )

            x += question_width

        # Tổng điểm
        c.rect(
            x,
            row_bottom,
            total_width,
            row_height,
        )

        tong_diem = ""

        if phieu:
            tong_diem = fmt_score(phieu.tong_diem)

        draw_centered(
            tong_diem,
            x,
            row_bottom,
            total_width,
            row_height,
            bold,
            12,
        )

        x += total_width

        # Ghi chú
        c.rect(
            x,
            row_bottom,
            note_width,
            row_height,
        )

        draw_left(
            phieu.ghi_chu if phieu else "",
            x,
            row_bottom,
            note_width,
            row_height,
            font,
            12,
        )

        return row_bottom

    def draw_last_page_signature():
        """
        Chỉ vẽ trên trang cuối cùng.
        """
        c.setFont(font, 11)
        c.drawString(
            left_margin,
            51 * mm,
            f"- Tổng số bài: {len(phieus)}",
        )

        signature_x = 154 * mm

        c.setFont(font, 11)
        c.drawCentredString(
            signature_x,
            47 * mm,
            "Ngày.....Tháng.....Năm.....",
        )

        c.setFont(bold, 12)
        c.drawCentredString(
            signature_x,
            39 * mm,
            "CÁN BỘ CHẤM THI",
        )

        c.setFont(font, 10)
        c.drawCentredString(
            signature_x,
            33 * mm,
            "(Ký và ghi rõ họ tên)",
        )

        if ten_can_bo:
            c.setFont(bold, 11)
            c.drawCentredString(
                signature_x,
                10 * mm,
                ten_can_bo,
            )

    # ------------------------------------------------------------------
    # TÍNH TOÁN KÍCH THƯỚC TRANG ĐỘNG
    # ------------------------------------------------------------------
    
    header_table_top = page_height - 65 * mm
    no_header_table_top = page_height - 15 * mm
    table_header_height = 15 * mm

    def get_max_rows(is_page_1, with_sig):
        # Chọn toạ độ bắt đầu của bảng tuỳ thuộc vào trang
        t_top = header_table_top if is_page_1 else no_header_table_top
        c_y = t_top - table_header_height
        
        # Nếu có chữ ký cần chừa 55mm từ dưới lên, nếu không chỉ chừa 15mm
        bottom_limit = 55 * mm if with_sig else 15 * mm
        return int((c_y - bottom_limit) / row_height)

    # Số lượng dòng tối đa cho các kịch bản
    max_p1_no_sig = get_max_rows(True, False)
    max_p1_sig = get_max_rows(True, True)
    max_pn_no_sig = get_max_rows(False, False)
    max_pn_sig = get_max_rows(False, True)

    total_phieus = len(phieus)
    sim_remaining = total_phieus
    total_pages = 0

    # Lặp ảo trước để tính toán chính xác số trang sẽ tạo
    while True:
        total_pages += 1
        is_p1 = (total_pages == 1)
        
        # Sức chứa ở trang hiện tại nếu đây là trang cuối (có chữ ký)
        m_sig = max_p1_sig if is_p1 else max_pn_sig
        
        # Sức chứa nếu đây KHÔNG phải là trang cuối
        m_no_sig = max_p1_no_sig if is_p1 else max_pn_no_sig

        if sim_remaining <= m_sig:
            break
        else:
            sim_remaining -= m_no_sig

    # ------------------------------------------------------------------
    # BẮT ĐẦU VẼ CÁC TRANG
    # ------------------------------------------------------------------
    current_index = 0

    for page_index in range(total_pages):
        if page_index > 0:
            c.showPage()

        is_page_1 = (page_index == 0)
        is_last_page = (page_index == total_pages - 1)

        # Header thông tin chỉ hiển thị ở trang đầu
        if is_page_1:
            table_top = draw_page_header()
        else:
            table_top = no_header_table_top

        current_y = draw_table_header(table_top)

        # Trang cuối vẽ ít dòng hơn để chừa chỗ ký
        if is_last_page:
            rows_to_draw = max_p1_sig if is_page_1 else max_pn_sig
        else:
            rows_to_draw = max_p1_no_sig if is_page_1 else max_pn_no_sig

        for slot in range(rows_to_draw):
            phieu = phieus[current_index] if current_index < total_phieus else None
            stt = current_index + 1
            
            current_y = draw_data_row(current_y, stt, phieu)
            current_index += 1

        # Chữ ký chỉ xuất hiện ở trang cuối cùng
        if is_last_page:
            draw_last_page_signature()

        # Mã biểu mẫu (Footer)
        c.setFont(font, 8)
        c.drawString(
            left_margin,
            8 * mm,
            "Mẫu CT.03",
        )

        # Số trang
        c.drawCentredString(
            page_width / 2,
            8 * mm,
            f"Trang {page_index + 1}/{total_pages}",
        )

    c.save()
    buffer.seek(0)

    filename = (
        f"phieu_cham_thi_so_{lan_cham}"
        f"_phien_{pt.pk}.pdf"
    )

    return FileResponse(
        buffer,
        filename=filename,
        content_type="application/pdf",
    )

@login_required
def cham_diem_doi_chieu_phien(request, phien_thi_id):
    if not (is_admin_manager(request.user) or in_groups(request.user, ["giam_khao", "truong_hoi_dong"])):
        return HttpResponseForbidden("Bạn không có quyền đối chiếu điểm.")
    pt = get_object_or_404(PhienThi.objects.select_related("lop", "mon"), pk=phien_thi_id)
    if not is_lan_full(pt, 2):
        messages.error(request, "CBCT 2 chưa chấm đủ số thí sinh đã thu bài. Chưa được đối chiếu toàn phiên.")
        return redirect("cham_diem_tong_hop_can_bo", lan_cham=2, phien_thi_id=pt.pk)
    cfg = get_config(pt, 1) or get_config(pt, 2); so_cau = int(cfg.so_cau if cfg else 2)
    bai_chams = ChamDiemBaiThi.objects.select_related("gan_token", "gan_token__hoc_vien", "token", "phien_thi").prefetch_related(Prefetch("phieu_cham", queryset=PhieuCham.objects.select_related("nguoi_cham").prefetch_related("chi_tiet").order_by("lan_cham", "id"))).filter(phien_thi=pt, gan_token__trang_thai__in=COLLECTED_ASSIGN_STATUSES).exclude(gan_token__trang_thai__in=CANCELLED_ASSIGN_STATUSES).order_by("gan_token__hoc_vien__so_bao_danh", "id")
    rows = []; all_done = True
    for bai in bai_chams:
        phieu1 = next((p for p in bai.phieu_cham.all() if p.lan_cham == 1 and p.trang_thai == "da_nop"), None)
        phieu2 = next((p for p in bai.phieu_cham.all() if p.lan_cham == 2 and p.trang_thai == "da_nop"), None)
        if not phieu1 or not phieu2:
            all_done = False; continue
        s1 = scores_from_phieu(phieu1); s2 = scores_from_phieu(phieu2); result = classify_score_difference(s1, s2, phieu1.tong_diem, phieu2.tong_diem)
        if result.action == AUTO_GK2 and not bai.doi_chieu_done:
            bai.max_do_lech = result.max_diff; bai.do_lech = result.total_diff; bai.hinh_thuc_xu_ly = AUTO_GK2; bai.ghi_chu_doi_chieu = result.note; bai.diem_chinh_thuc = phieu2.tong_diem; bai.diem_xu_ly = phieu2.tong_diem; bai.doi_chieu_done = True; bai.trang_thai = "hoan_tat"
            bai.save(update_fields=["max_do_lech", "do_lech", "hinh_thuc_xu_ly", "ghi_chu_doi_chieu", "diem_chinh_thuc", "diem_xu_ly", "doi_chieu_done", "trang_thai", "updated_at"])
        if result.need_processing and not bai.doi_chieu_done:
            all_done = False
        rows.append({"bai": bai, "token_id": getattr(bai.token, "id", ""), "phieu1": phieu1, "phieu2": phieu2, "scores1": s1, "scores2": s2, "diffs": result.question_diffs, "total_diff": result.total_diff, "max_diff": result.max_diff, "action": result.action, "action_label": ACTION_LABELS.get(result.action, result.action), "note": result.note, "doi_chieu_done": bai.doi_chieu_done, "diem_chinh_thuc": bai.diem_chinh_thuc})
    return render(
        request, 
        "exam_token/cham_diem_doi_chieu_phien.html", 
        {"pt": pt, "rows": rows, "cau_range": range(1, so_cau + 1), "can_publish": all_done and bool(rows)}
        )


@login_required
def cham_diem_xu_ly_lech(request, bai_cham_id):
    bai = get_object_or_404(ChamDiemBaiThi.objects.select_related("phien_thi", "phien_thi__lop", "phien_thi__mon", "token"), pk=bai_cham_id)
    if not (is_admin_manager(request.user) or in_groups(request.user, ["truong_hoi_dong", "giam_khao"])):
        return HttpResponseForbidden("Bạn không có quyền xử lý lệch điểm.")
    phieu1 = phieu_for_bai(bai, 1); phieu2 = phieu_for_bai(bai, 2)
    if not phieu1 or not phieu2:
        messages.error(request, "Bài này chưa đủ 2 phiếu chấm."); return redirect("cham_diem_doi_chieu_phien", phien_thi_id=bai.phien_thi_id)
    cfg = get_config(bai.phien_thi, 1) or get_config(bai.phien_thi, 2); so_cau = int(cfg.so_cau if cfg else 2)
    s1 = scores_from_phieu(phieu1); s2 = scores_from_phieu(phieu2); result = classify_score_difference(s1, s2, phieu1.tong_diem, phieu2.tong_diem)
    if request.method == "POST":
        try:
            rows_score, total = collect_scores_from_post(request, so_cau)
            ten = request.POST.get("ten_can_bo_cham", "").strip() or ("CBCT thống nhất" if result.action != "cham_lan_3" else "Lãnh đạo chấm lần 3")
            with transaction.atomic():
                phieu3 = phieu_for_bai(bai, 3)
                if phieu3:
                    phieu3.tong_diem = total; phieu3.nguoi_cham = request.user; phieu3.ten_can_bo_cham = ten; phieu3.so_cau = so_cau; phieu3.trang_thai = "da_nop"; phieu3.submitted_at = timezone.now(); phieu3.ghi_chu = request.POST.get("ghi_chu", "").strip(); phieu3.save(); phieu3.chi_tiet.all().delete()
                else:
                    phieu3 = PhieuCham.objects.create(bai_cham=bai, lan_cham=3, nguoi_cham=request.user, ten_can_bo_cham=ten, so_cau=so_cau, tong_diem=total, trang_thai="da_nop", submitted_at=timezone.now(), ghi_chu=request.POST.get("ghi_chu", "").strip())
                PhieuChamChiTiet.objects.bulk_create([PhieuChamChiTiet(phieu_cham=phieu3, cau_so=cau, diem=diem) for cau, diem in rows_score])
                bai.max_do_lech = result.max_diff; bai.do_lech = result.total_diff; bai.hinh_thuc_xu_ly = result.action; bai.ghi_chu_doi_chieu = ACTION_LABELS.get(result.action, result.action); bai.diem_xu_ly = total; bai.diem_chinh_thuc = total; bai.doi_chieu_done = True; bai.trang_thai = "hoan_tat"; bai.save(update_fields=["max_do_lech", "do_lech", "hinh_thuc_xu_ly", "ghi_chu_doi_chieu", "diem_xu_ly", "diem_chinh_thuc", "doi_chieu_done", "trang_thai", "updated_at"])
            messages.success(request, "Đã xử lý lệch điểm."); return redirect("cham_diem_doi_chieu_phien", phien_thi_id=bai.phien_thi_id)
        except Exception as exc:
            messages.error(request, str(exc))
    return render(request, "exam_token/cham_diem_xu_ly_lech.html", {"bai": bai, "phieu1": phieu1, "phieu2": phieu2, "scores1": s1, "scores2": s2, "diffs": result.question_diffs, "total_diff": result.total_diff, "max_diff": result.max_diff, "action_label": ACTION_LABELS.get(result.action, result.action), "note": result.note, "cau_range": range(1, so_cau + 1), "score_rows": score_rows(so_cau, phieu_for_bai(bai, 3))})


@login_required
def xuat_bang_diem_tong_hop_cuoi(request, phien_thi_id):
    if not (is_admin_manager(request.user) or in_groups(request.user, ["truong_hoi_dong", "giam_khao"])):
        return HttpResponseForbidden("Bạn không có quyền xuất bảng điểm.")
    pt = get_object_or_404(PhienThi, pk=phien_thi_id)
    unfinished = ChamDiemBaiThi.objects.filter(phien_thi=pt, gan_token__trang_thai__in=COLLECTED_ASSIGN_STATUSES, doi_chieu_done=False).count()
    if unfinished:
        messages.error(request, "Còn bài chưa xử lý lệch điểm. Chưa được xuất bảng điểm cuối.")
        return redirect("cham_diem_doi_chieu_phien", phien_thi_id=pt.pk)
    ChamDiemBaiThi.objects.filter(phien_thi=pt, published_at__isnull=True).update(published_at=timezone.now())
    messages.success(request, "Đã xuất bản điểm tổng hợp cuối cùng.")
    return redirect("bang_diem_lop")


@login_required
def cham_diem_tong_hop_man_hinh(request):
    """Trang xem điểm tổng hợp trực tiếp trên màn hình, không cần quét QR trước."""
    if not (is_admin_manager(request.user) or in_groups(request.user, ["giam_khao", "truong_hoi_dong"])):
        return HttpResponseForbidden("Bạn không có quyền xem điểm tổng hợp.")

    q = (request.GET.get("q") or "").strip()
    selected_id = (request.GET.get("phien_thi") or "").strip()

    phien_qs = PhienThi.objects.select_related("lop", "mon").order_by("-id")
    if q:
        q_filter = Q(lop__ten_lop__icontains=q) | Q(mon__ten_mon__icontains=q)
        if q.isdigit():
            q_filter = q_filter | Q(id=int(q))
        phien_qs = phien_qs.filter(q_filter)

    phien_list = list(phien_qs[:100])
    selected_pt = None
    rows = []
    cfg1 = cfg2 = None
    required = scored1 = scored2 = 0
    so_cau = 2
    can_open_compare = False

    if selected_id:
        selected_pt = get_object_or_404(PhienThi.objects.select_related("lop", "mon"), pk=selected_id)
        cfg1 = get_config(selected_pt, 1)
        cfg2 = get_config(selected_pt, 2)
        cfg_any = cfg1 or cfg2
        so_cau = int(cfg_any.so_cau if cfg_any else 2)
        required = required_students_count(selected_pt)
        scored1 = scored_students_count(selected_pt, 1)
        scored2 = scored_students_count(selected_pt, 2)
        can_open_compare = required > 0 and scored2 >= required

        assignments = (
            GanTokenBaiThi.objects
            .select_related("hoc_vien", "token")
            .filter(phien_thi=selected_pt, trang_thai__in=COLLECTED_ASSIGN_STATUSES)
            .exclude(trang_thai__in=CANCELLED_ASSIGN_STATUSES)
            .order_by("hoc_vien__so_bao_danh", "hoc_vien_id", "id")
        )

        by_student = {}
        student_order = []
        for a in assignments:
            hv_id = a.hoc_vien_id
            if hv_id not in by_student:
                by_student[hv_id] = {"hoc_vien_id": hv_id, "token_ids": [], "first_assignment": a}
                student_order.append(hv_id)
            token_id = getattr(a.token, "id", "") if a.token_id else ""
            if token_id and token_id not in by_student[hv_id]["token_ids"]:
                by_student[hv_id]["token_ids"].append(token_id)

        bai_by_student = {}
        if student_order:
            bai_qs = (
                ChamDiemBaiThi.objects
                .select_related("gan_token", "gan_token__hoc_vien", "token")
                .prefetch_related(Prefetch(
                    "phieu_cham",
                    queryset=PhieuCham.objects.select_related("nguoi_cham").prefetch_related("chi_tiet").order_by("lan_cham", "id"),
                ))
                .filter(phien_thi=selected_pt, gan_token__hoc_vien_id__in=student_order)
                .order_by("id")
            )
            for bai in bai_qs:
                hv_id = bai.gan_token.hoc_vien_id if bai.gan_token_id else None
                if hv_id and hv_id not in bai_by_student:
                    bai_by_student[hv_id] = bai

        for hv_id in student_order:
            item = by_student[hv_id]
            bai = bai_by_student.get(hv_id)
            phieu1 = phieu2 = phieu3 = None
            s1 = {}
            s2 = {}
            s3 = {}
            diffs = {}
            total_diff = ""
            max_diff = ""
            action_label = ""
            note = "Chưa chấm"
            status = "Chưa chấm"
            final_score = ""
            need_processing = False
            doi_chieu_done = False

            if bai:
                phieus = list(bai.phieu_cham.all())
                phieu1 = next((p for p in phieus if p.lan_cham == 1 and p.trang_thai == "da_nop"), None)
                phieu2 = next((p for p in phieus if p.lan_cham == 2 and p.trang_thai == "da_nop"), None)
                phieu3 = next((p for p in phieus if p.lan_cham == 3 and p.trang_thai == "da_nop"), None)
                s1 = scores_from_phieu(phieu1)
                s2 = scores_from_phieu(phieu2)
                s3 = scores_from_phieu(phieu3)
                final_score = fmt_score(getattr(bai, "diem_chinh_thuc", ""))
                doi_chieu_done = bool(getattr(bai, "doi_chieu_done", False))

                if phieu1 and phieu2:
                    result = classify_score_difference(s1, s2, phieu1.tong_diem, phieu2.tong_diem)
                    diffs = result.question_diffs
                    total_diff = result.total_diff
                    max_diff = result.max_diff
                    need_processing = bool(result.need_processing and not doi_chieu_done)
                    action_label = ACTION_LABELS.get(getattr(bai, "hinh_thuc_xu_ly", "") or result.action, result.action)
                    note = getattr(bai, "ghi_chu_doi_chieu", "") or result.note
                    if doi_chieu_done:
                        status = "Đã xử lý"
                    elif result.need_processing:
                        status = "Cần xử lý lệch"
                    else:
                        status = "Tự động lấy CBCT 2"
                elif phieu1 and not phieu2:
                    status = "Chờ CBCT 2"
                    note = "CBCT 1 đã chấm, CBCT 2 chưa chấm"
                elif phieu2 and not phieu1:
                    status = "Thiếu CBCT 1"
                    note = "Có phiếu CBCT 2 nhưng chưa có phiếu CBCT 1"

            rows.append({
                "bai": bai,
                "token_ids": ", ".join(str(x) for x in item["token_ids"]),
                "phieu1": phieu1,
                "phieu2": phieu2,
                "phieu3": phieu3,
                "scores1": s1,
                "scores2": s2,
                "scores3": s3,
                "diffs": diffs,
                "total_diff": total_diff,
                "max_diff": max_diff,
                "final_score": final_score,
                "action_label": action_label,
                "note": note,
                "status": status,
                "need_processing": need_processing,
                "doi_chieu_done": doi_chieu_done,
            })

    return render(request, "exam_token/cham_diem_tong_hop_man_hinh.html", {
        "q": q,
        "phien_list": phien_list,
        "selected_pt": selected_pt,
        "cfg1": cfg1,
        "cfg2": cfg2,
        "required": required,
        "scored1": scored1,
        "scored2": scored2,
        "so_cau": so_cau,
        "cau_range": range(1, so_cau + 1),
        "rows": rows,
        "can_open_compare": can_open_compare,
    })

def _collect_sheet_scores_from_post(request, prefix, so_cau):
    rows = []
    total = Decimal("0.00")

    for cau_so in range(1, int(so_cau) + 1):
        raw_value = request.POST.get(
            f"{prefix}_diem_{cau_so}",
            "",
        )

        if str(raw_value or "").strip() == "":
            raise ValueError(
                f"Vui lòng nhập điểm phiếu {prefix[-1]} câu {cau_so}."
            )

        diem = parse_smart_score(raw_value)
        rows.append((cau_so, diem))
        total += diem

    total = total.quantize(Decimal("0.01"))

    if total > Decimal("10.00"):
        raise ValueError(
            f"Tổng điểm phiếu {prefix[-1]} không được vượt quá 10."
        )

    return rows, total


def _replace_phieu_scores(
    phieu,
    rows,
    total,
    note,
):
    phieu.tong_diem = total
    phieu.ghi_chu = str(note or "").strip()
    phieu.submitted_at = timezone.now()
    phieu.trang_thai = "da_nop"

    phieu.save(
        update_fields=[
            "tong_diem",
            "ghi_chu",
            "submitted_at",
            "trang_thai",
        ]
    )

    phieu.chi_tiet.all().delete()

    PhieuChamChiTiet.objects.bulk_create(
        [
            PhieuChamChiTiet(
                phieu_cham=phieu,
                cau_so=cau_so,
                diem=diem,
            )
            for cau_so, diem in rows
        ]
    )


def _cancel_active_third_sheet(
    bai,
    request,
    reason,
):
    now = timezone.now()

    phieu3_list = list(
        PhieuCham.objects
        .select_for_update()
        .filter(
            bai_cham=bai,
            lan_cham=3,
            trang_thai="da_nop",
        )
        .order_by("id")
    )

    for phieu3 in phieu3_list:
        old_note = str(phieu3.ghi_chu or "").strip()
        cancel_note = (
            f"Hủy lúc {timezone.localtime(now):%d/%m/%Y %H:%M} "
            f"do sửa lại phiếu GK1/GK2. "
            f"Lý do: {reason}"
        )

        phieu3.trang_thai = "huy"
        phieu3.is_locked = True
        phieu3.locked_at = now
        phieu3.ghi_chu = (
            f"{old_note}\n{cancel_note}".strip()
            if old_note
            else cancel_note
        )

        phieu3.save(
            update_fields=[
                "trang_thai",
                "is_locked",
                "locked_at",
                "ghi_chu",
            ]
        )

    return len(phieu3_list)


def _recalculate_bai_from_two_sheets(
    bai,
    phieu1,
    phieu2,
):
    scores1 = {
        int(item.cau_so): item.diem
        for item in phieu1.chi_tiet.all()
    }
    scores2 = {
        int(item.cau_so): item.diem
        for item in phieu2.chi_tiet.all()
    }

    result = classify_score_difference(
        scores1,
        scores2,
        phieu1.tong_diem,
        phieu2.tong_diem,
    )

    bai.max_do_lech = result.max_diff
    bai.do_lech = result.total_diff
    bai.hinh_thuc_xu_ly = result.action
    bai.ghi_chu_doi_chieu = result.note
    bai.published_at = None

    if not result.need_processing:
        # Trường hợp lệch trong ngưỡng tự động:
        # lấy điểm của phiếu GK2.
        bai.diem_chinh_thuc = phieu2.tong_diem
        bai.diem_xu_ly = phieu2.tong_diem
        bai.doi_chieu_done = True
        bai.trang_thai = "hoan_tat"
    else:
        # Hai phiếu mới còn lệch:
        # hủy kết quả cũ và đưa về trạng thái cần xử lý lại.
        bai.diem_chinh_thuc = None
        bai.diem_xu_ly = None
        bai.doi_chieu_done = False
        bai.trang_thai = "can_cham_thong_nhat"

    bai.save(
        update_fields=[
            "max_do_lech",
            "do_lech",
            "hinh_thuc_xu_ly",
            "ghi_chu_doi_chieu",
            "published_at",
            "diem_chinh_thuc",
            "diem_xu_ly",
            "doi_chieu_done",
            "trang_thai",
            "updated_at",
        ]
    )

    return result


@login_required
def sua_phieu_cham_hoc_vien(
    request,
    bai_cham_id,
):
    """
    Sửa đồng thời phiếu GK1 và GK2 của một học viên.

    Khi lưu:
    - cập nhật trực tiếp hai phiếu hiện có;
    - hủy mọi phiếu lần 3 đang hoạt động;
    - xóa dữ liệu đối chiếu cũ;
    - chạy lại quy tắc đối chiếu từ hai phiếu mới;
    - nếu đủ ngưỡng tự động thì lấy điểm GK2;
    - nếu còn lệch thì đưa bài về trạng thái cần xử lý lại.
    """

    if not in_groups(
        request.user,
        [
            "giam_khao",
            "admin",
            "quan_ly_thi",
        ],
    ):
        return HttpResponseForbidden(
            "Bạn không có quyền sửa phiếu chấm."
        )

    bai = get_object_or_404(
        ChamDiemBaiThi.objects
        .select_related(
            "phien_thi",
            "phien_thi__lop",
            "phien_thi__mon",
            "gan_token",
            "gan_token__hoc_vien",
        )
        .prefetch_related(
            Prefetch(
                "phieu_cham",
                queryset=(
                    PhieuCham.objects
                    .select_related("nguoi_cham")
                    .prefetch_related("chi_tiet")
                    .order_by("lan_cham", "id")
                ),
            )
        ),
        pk=bai_cham_id,
    )

    hoc_vien = bai.gan_token.hoc_vien

    phieu1 = phieu_for_bai(bai, 1)
    phieu2 = phieu_for_bai(bai, 2)
    phieu3 = phieu_for_bai(bai, 3)

    if not phieu1 or not phieu2:
        messages.error(
            request,
            "Học viên chưa có đủ phiếu chấm 1 và phiếu chấm 2.",
        )
        return redirect(
            f"{reverse('bang_diem_lop')}"
            f"?phien_thi={bai.phien_thi_id}"
        )

    so_cau = max(
        int(phieu1.so_cau or 0),
        int(phieu2.so_cau or 0),
        2,
    )

    scores1 = scores_from_phieu(phieu1)
    scores2 = scores_from_phieu(phieu2)

    if request.method == "POST":
        reason = request.POST.get(
            "ly_do_sua",
            "",
        ).strip()

        if not reason:
            messages.error(
                request,
                "Vui lòng nhập lý do sửa điểm.",
            )
        else:
            try:
                rows1, total1 = _collect_sheet_scores_from_post(
                    request,
                    "gk1",
                    so_cau,
                )
                rows2, total2 = _collect_sheet_scores_from_post(
                    request,
                    "gk2",
                    so_cau,
                )

                old_data = {
                    "phieu1": {
                        "id": phieu1.pk,
                        "tong_diem": str(phieu1.tong_diem),
                        "scores": {
                            str(key): str(value)
                            for key, value in scores1.items()
                        },
                    },
                    "phieu2": {
                        "id": phieu2.pk,
                        "tong_diem": str(phieu2.tong_diem),
                        "scores": {
                            str(key): str(value)
                            for key, value in scores2.items()
                        },
                    },
                    "phieu3_id": (
                        phieu3.pk
                        if phieu3
                        else None
                    ),
                    "diem_chinh_thuc": (
                        str(bai.diem_chinh_thuc)
                        if bai.diem_chinh_thuc is not None
                        else None
                    ),
                }

                with transaction.atomic():
                    locked_bai = (
                        ChamDiemBaiThi.objects
                        .select_for_update()
                        .get(pk=bai.pk)
                    )

                    locked_phieu1 = (
                        PhieuCham.objects
                        .select_for_update()
                        .prefetch_related("chi_tiet")
                        .get(pk=phieu1.pk)
                    )
                    locked_phieu2 = (
                        PhieuCham.objects
                        .select_for_update()
                        .prefetch_related("chi_tiet")
                        .get(pk=phieu2.pk)
                    )

                    _replace_phieu_scores(
                        locked_phieu1,
                        rows1,
                        total1,
                        request.POST.get(
                            "ghi_chu_gk1",
                            "",
                        ),
                    )
                    _replace_phieu_scores(
                        locked_phieu2,
                        rows2,
                        total2,
                        request.POST.get(
                            "ghi_chu_gk2",
                            "",
                        ),
                    )

                    cancelled_third_count = (
                        _cancel_active_third_sheet(
                            locked_bai,
                            request,
                            reason,
                        )
                    )

                    # Kết quả đối chiếu trước đây không còn giá trị.
                    DoiChieuChamDiem.objects.filter(
                        bai_cham=locked_bai
                    ).delete()

                    locked_phieu1.refresh_from_db()
                    locked_phieu2.refresh_from_db()

                    locked_phieu1 = (
                        PhieuCham.objects
                        .prefetch_related("chi_tiet")
                        .get(pk=locked_phieu1.pk)
                    )
                    locked_phieu2 = (
                        PhieuCham.objects
                        .prefetch_related("chi_tiet")
                        .get(pk=locked_phieu2.pk)
                    )

                    result = _recalculate_bai_from_two_sheets(
                        locked_bai,
                        locked_phieu1,
                        locked_phieu2,
                    )

                new_data = {
                    "phieu1": {
                        "id": phieu1.pk,
                        "tong_diem": str(total1),
                        "scores": {
                            str(cau_so): str(diem)
                            for cau_so, diem in rows1
                        },
                    },
                    "phieu2": {
                        "id": phieu2.pk,
                        "tong_diem": str(total2),
                        "scores": {
                            str(cau_so): str(diem)
                            for cau_so, diem in rows2
                        },
                    },
                    "cancelled_phieu3_count": cancelled_third_count,
                    "result_action": result.action,
                    "result_note": result.note,
                    "diem_chinh_thuc": (
                        str(total2)
                        if not result.need_processing
                        else None
                    ),
                    "ly_do_sua": reason,
                }

                try:
                    from .services import log_action

                    log_action(
                        request,
                        "edit_two_score_sheets",
                        bai.phien_thi,
                        "cham_diem_bai_thi",
                        bai.pk,
                        (
                            "Sửa phiếu GK1 và GK2; "
                            f"hủy {cancelled_third_count} phiếu lần 3."
                        ),
                        old_data=old_data,
                        new_data=new_data,
                    )
                except Exception:
                    pass

                if result.need_processing:
                    messages.warning(
                        request,
                        (
                            "Đã sửa hai phiếu và hủy phiếu lần 3. "
                            "Hai phiếu mới vẫn còn lệch nên bài được "
                            "chuyển về trạng thái cần xử lý lại."
                        ),
                    )
                else:
                    messages.success(
                        request,
                        (
                            "Đã sửa hai phiếu, hủy phiếu lần 3 và "
                            "tính lại điểm chính thức theo phiếu GK2."
                        ),
                    )

                return redirect(
                    f"{reverse('bang_diem_lop')}"
                    f"?phien_thi={bai.phien_thi_id}"
                )

            except Exception as exc:
                messages.error(request, str(exc))

    # Đọc lại dữ liệu từ POST để không mất nội dung khi nhập sai.
    score_rows_data = []

    for cau_so in range(1, so_cau + 1):
        if request.method == "POST":
            gk1_value = request.POST.get(
                f"gk1_diem_{cau_so}",
                "",
            )
            gk2_value = request.POST.get(
                f"gk2_diem_{cau_so}",
                "",
            )
        else:
            gk1_value = fmt_score(
                scores1.get(cau_so)
            )
            gk2_value = fmt_score(
                scores2.get(cau_so)
            )

        score_rows_data.append({
            "cau_so": cau_so,
            "gk1": gk1_value,
            "gk2": gk2_value,
        })

    return render(
        request,
        "exam_token/sua_phieu_cham_hoc_vien.html",
        {
            "bai": bai,
            "hoc_vien": hoc_vien,
            "phieu1": phieu1,
            "phieu2": phieu2,
            "phieu3": phieu3,
            "so_cau": so_cau,
            "score_rows": score_rows_data,
        },
    )

from django.views.decorators.http import require_POST

EDIT_SCORE_SESSION_KEY = "cham_thi_edit_request"


def get_edit_request(request):
    data = request.session.get(EDIT_SCORE_SESSION_KEY)

    if not isinstance(data, dict):
        return None

    try:
        return {
            "phien_thi_id": int(data["phien_thi_id"]),
            "lan_cham": int(data["lan_cham"]),
        }
    except (KeyError, TypeError, ValueError):
        request.session.pop(EDIT_SCORE_SESSION_KEY, None)
        request.session.modified = True
        return None


def set_edit_request(request, phien_thi_id, lan_cham):
    request.session[EDIT_SCORE_SESSION_KEY] = {
        "phien_thi_id": int(phien_thi_id),
        "lan_cham": int(lan_cham),
    }
    request.session.modified = True


def clear_edit_request(request):
    request.session.pop(EDIT_SCORE_SESSION_KEY, None)
    request.session.modified = True


@login_required
@require_POST
def bat_dau_sua_phieu_tong_hop(request):
    """
    Bật chế độ sửa chung cho một phiên thi và một lượt chấm.

    Không chọn học viên trước.
    Cán bộ sang trang chấm thi rồi quét lại QR của bài cần sửa.
    """
    if not in_groups(
        request.user,
        ["giam_khao", "admin", "quan_ly_thi"],
    ):
        return HttpResponseForbidden("Bạn không có quyền sửa điểm.")

    try:
        phien_thi_id = int(request.POST.get("phien_thi_id"))
        lan_cham = int(request.POST.get("lan_cham"))
    except (TypeError, ValueError):
        messages.error(
            request,
            "Thông tin phiên thi hoặc lượt chấm không hợp lệ.",
        )
        return redirect("cham_diem_tong_hop_man_hinh")

    if lan_cham not in (1, 2):
        messages.error(
            request,
            "Chỉ được sửa phiếu chấm lần 1 hoặc lần 2.",
        )
        return redirect(
            "cham_diem_tong_hop_can_bo",
            lan_cham=lan_cham,
            phien_thi_id=phien_thi_id,
        )

    phien_thi = get_object_or_404(
        PhienThi.objects.select_related("lop", "mon"),
        pk=phien_thi_id,
    )

    clear_current_scoring_config(request)
    set_edit_request(request, phien_thi.pk, lan_cham)

    messages.info(
        request,
        (
            f"Đã bật chế độ sửa điểm lượt {lan_cham} cho "
            f"{phien_thi.lop.ten_lop} - {phien_thi.mon.ten_mon}. "
            "Vui lòng quét lại QR bài cần sửa."
        ),
    )

    return redirect("cham_thi")

def restore_own_active_scoring_config(request, scanned_phien_thi):
    """
    Khôi phục ca chấm đang hoạt động của chính tài khoản hiện tại
    khi cán bộ reload trang hoặc session bị mất cấu hình.
    """
    if not request.user or not request.user.is_authenticated:
        return None

    config = (
        CauHinhChamThi.objects
        .select_related(
            "phien_thi",
            "phien_thi__lop",
            "phien_thi__mon",
            "created_by",
        )
        .filter(
            phien_thi=scanned_phien_thi,
            created_by=request.user,
            is_active=True,
            is_locked=False,
        )
        .order_by("-created_at", "-id")
        .first()
    )

    if config:
        set_current_scoring_config(request, config)

    return config


