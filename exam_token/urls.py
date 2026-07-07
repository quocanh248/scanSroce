from django.urls import path

from . import cham_diem_workflow as cdw
from . import views


urlpatterns = [
    path("", views.root_redirect, name="home"),
    path("dang-nhap/", views.login_view, name="login"),
    path("dang-xuat/", views.logout_view, name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("thi-sinh/import/", views.import_students, name="import_students"),
    path("phien-thi/tao/", views.create_session, name="create_session"),
    path("phien-thi/<int:pk>/quet/", views.assign_scan, name="assign_scan"),
    path("phien-thi/<int:pk>/bien-ban.pdf", views.bien_ban_thi_pdf, name="bien_ban_thi_pdf"),
    path("qr/dot-in/", views.qr_batches, name="qr_batches"),
    path("qr/dot-in/<int:pk>/in.pdf", views.qr_batch_pdf, name="qr_batch_pdf"),
    path("qr/dot-in/<int:pk>/excel/", views.qr_batch_excel, name="qr_batch_excel"),
    path("quan-tri/users/", views.manage_users, name="manage_users"),
    path("lich-su/", views.logs, name="logs"),
    path("phien-thi/<int:pk>/logs/", views.session_logs, name="session_logs"),

    # Một menu chấm thi duy nhất.
    path("cham-thi/", cdw.cham_thi, name="cham_thi"),

    # Giữ URL cũ để bookmark không bị 404; hai view này chỉ redirect về cham_thi.
    path("cham-diem/gk1/", cdw.cham_diem_gk1, name="cham_diem_gk1"),
    path("cham-diem/gk2/", cdw.cham_diem_gk2, name="cham_diem_gk2"),

    path("cham-diem/", views.score_list, name="score_list"),
    path("cham-diem/bang-diem-lop/", views.bang_diem_lop, name="bang_diem_lop"),
    path("cham-diem/bang-diem-lop/pdf/", views.bang_diem_lop_pdf, name="bang_diem_lop_pdf"),
    path("cham-diem/doi-chieu/<int:pk>/", views.cham_diem_doi_chieu, name="cham_diem_doi_chieu"),
    path("cham-diem/thong-nhat/<int:pk>/", views.cham_diem_thong_nhat, name="cham_diem_thong_nhat"),
    path("cham-diem/tong-hop/", cdw.cham_diem_tong_hop_man_hinh, name="cham_diem_tong_hop_man_hinh"),
    path(
        "cham-diem/tong-hop/<int:lan_cham>/<int:phien_thi_id>/",
        cdw.cham_diem_tong_hop_can_bo,
        name="cham_diem_tong_hop_can_bo",
    ),
    path(
        "cham-diem/phieu-cham-pdf/<int:lan_cham>/<int:phien_thi_id>/",
        cdw.phieu_cham_can_bo_pdf,
        name="phieu_cham_can_bo_pdf",
    ),
    path(
        "cham-diem/doi-chieu-phien/<int:phien_thi_id>/",
        cdw.cham_diem_doi_chieu_phien,
        name="cham_diem_doi_chieu_phien",
    ),
    path(
        "cham-diem/xu-ly-lech/<int:bai_cham_id>/",
        cdw.cham_diem_xu_ly_lech,
        name="cham_diem_xu_ly_lech",
    ),
    path(
        "cham-diem/xuat-ban-diem/<int:phien_thi_id>/",
        cdw.xuat_bang_diem_tong_hop_cuoi,
        name="xuat_bang_diem_tong_hop_cuoi",
    ),
    path("cham-diem/<int:pk>/", views.score_detail, name="score_detail"),
    path("cham-diem/bang-diem-lop/pdf/",views.bang_diem_lop_pdf,name="bang_diem_lop_pdf",),
    path("cham-diem/bang-diem-lop/excel/",views.bang_diem_lop_excel,name="bang_diem_lop_excel",),
    path("cham-diem/bang-diem-lop/sua/<int:bai_cham_id>/",cdw.sua_phieu_cham_hoc_vien,name="sua_phieu_cham_hoc_vien",),
    path("cham-thi/bat-dau-sua-tong-hop/",cdw.bat_dau_sua_phieu_tong_hop,name="bat_dau_sua_phieu_tong_hop",),
    path("cham-diem/bang-diem-lop/log/<int:bai_cham_id>/",views.lich_su_phieu_cham_json,name="lich_su_phieu_cham_json",
),
]
