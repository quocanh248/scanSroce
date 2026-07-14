(function () {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    const modal = document.getElementById("globalConfirmModal");
    const dialog = document.getElementById("globalConfirmDialog");
    const titleElement = document.getElementById("globalConfirmTitle");
    const messageElement = document.getElementById(
      "globalConfirmMessage"
    );
    const cancelButton = document.getElementById(
      "globalConfirmCancelBtn"
    );
    const acceptButton = document.getElementById(
      "globalConfirmAcceptBtn"
    );

    if (
      !modal ||
      !dialog ||
      !titleElement ||
      !messageElement ||
      !cancelButton ||
      !acceptButton
    ) {
      return;
    }

    let pendingForm = null;
    let pendingSubmitter = null;
    let lastFocusedElement = null;
    let bypassConfirmForm = null;

    function openModal(form, submitter) {
      pendingForm = form;
      pendingSubmitter = submitter || null;
      lastFocusedElement = document.activeElement;

      titleElement.textContent =
        form.dataset.confirmTitle || "Xác nhận thao tác";

      messageElement.textContent =
        form.dataset.confirmMessage ||
        "Bạn có chắc chắn muốn thực hiện thao tác này?";

      acceptButton.textContent =
        form.dataset.confirmLabel || "Xác nhận";

      cancelButton.textContent =
        form.dataset.confirmCancelLabel || "Hủy";

      /*
       * Có thể chọn màu nút:
       * red, indigo, amber, emerald hoặc slate.
       */
      const buttonStyle =
        form.dataset.confirmStyle || "red";

      const buttonClasses = {
        red: [
          "bg-red-500",
          "hover:bg-red-600",
          "focus:ring-red-300",
        ],
        indigo: [
          "bg-indigo-600",
          "hover:bg-indigo-700",
          "focus:ring-indigo-300",
        ],
        amber: [
          "bg-amber-500",
          "hover:bg-amber-600",
          "focus:ring-amber-300",
        ],
        emerald: [
          "bg-emerald-600",
          "hover:bg-emerald-700",
          "focus:ring-emerald-300",
        ],
        slate: [
          "bg-slate-700",
          "hover:bg-slate-800",
          "focus:ring-slate-400",
        ],
      };

      Object.values(buttonClasses)
        .flat()
        .forEach(function (className) {
          acceptButton.classList.remove(className);
        });

      const selectedClasses =
        buttonClasses[buttonStyle] || buttonClasses.red;

      selectedClasses.forEach(function (className) {
        acceptButton.classList.add(className);
      });

      acceptButton.disabled = false;

      modal.classList.remove("hidden");
      modal.classList.add("flex");

      document.body.classList.add("overflow-hidden");

      setTimeout(function () {
        acceptButton.focus();
      }, 50);
    }

    function closeModal() {
      modal.classList.add("hidden");
      modal.classList.remove("flex");

      document.body.classList.remove("overflow-hidden");

      acceptButton.disabled = false;

      pendingForm = null;
      pendingSubmitter = null;

      if (
        lastFocusedElement &&
        typeof lastFocusedElement.focus === "function"
      ) {
        lastFocusedElement.focus();
      }

      lastFocusedElement = null;
    }

    /*
     * Lắng nghe tất cả form có data-confirm-form,
     * kể cả form được thêm vào trang sau khi tải.
     */
    document.addEventListener("submit", function (event) {
      const form = event.target;

      if (
        !(form instanceof HTMLFormElement) ||
        !form.matches("[data-confirm-form]")
      ) {
        return;
      }

      /*
       * Cho phép submit sau khi người dùng đã xác nhận.
       */
      if (form === bypassConfirmForm) {
        bypassConfirmForm = null;
        return;
      }

      event.preventDefault();

      openModal(form, event.submitter);
    });

    cancelButton.addEventListener("click", closeModal);

    /*
     * Bấm vào phần nền ngoài hộp modal để đóng.
     */
    modal.addEventListener("click", function (event) {
      if (event.target === modal) {
        closeModal();
      }
    });

    /*
     * Không cho click trong hộp dialog truyền ra nền.
     */
    dialog.addEventListener("click", function (event) {
      event.stopPropagation();
    });

    document.addEventListener("keydown", function (event) {
      if (modal.classList.contains("hidden")) {
        return;
      }

      if (event.key === "Escape") {
        event.preventDefault();
        closeModal();
      }
    });

    acceptButton.addEventListener("click", function () {
      if (!pendingForm) {
        closeModal();
        return;
      }

      const form = pendingForm;
      const submitter = pendingSubmitter;

      acceptButton.disabled = true;
      bypassConfirmForm = form;

      modal.classList.add("hidden");
      modal.classList.remove("flex");
      document.body.classList.remove("overflow-hidden");

      pendingForm = null;
      pendingSubmitter = null;

      /*
       * requestSubmit giữ validation HTML và name/value
       * của nút submit được người dùng bấm.
       */
      if (
        submitter instanceof HTMLButtonElement ||
        submitter instanceof HTMLInputElement
      ) {
        form.requestSubmit(submitter);
      } else {
        form.requestSubmit();
      }

      /*
       * Tránh giữ cờ bỏ qua nếu trình duyệt không submit
       * vì một lý do nào đó.
       */
      setTimeout(function () {
        if (bypassConfirmForm === form) {
          bypassConfirmForm = null;
          acceptButton.disabled = false;
        }
      }, 100);
    });
  });
})();