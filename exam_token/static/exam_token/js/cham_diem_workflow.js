(function () {
  "use strict";

  function parseSmartScore(rawValue) {
    const raw = String(rawValue ?? "").trim().replace(",", ".");

    if (!raw) {
      return null;
    }

    let value;

    if (raw.includes(".")) {
      value = Number(raw);
    } else if (raw === "10" || raw === "100") {
      value = 10;
    } else if (/^\d$/.test(raw)) {
      value = Number(raw);
    } else if (/^\d{2}$/.test(raw)) {
      value = Number(raw) / 10;
    } else if (/^\d{3}$/.test(raw)) {
      value = Number(raw) / 100;
    } else {
      return Number.NaN;
    }

    if (!Number.isFinite(value) || value < 0 || value > 10) {
      return Number.NaN;
    }

    return Math.round(value * 100) / 100;
  }

  function formatScore(value) {
    if (!Number.isFinite(value)) {
      return "Lỗi";
    }

    return String(Number(value.toFixed(2)));
  }

  function initScoreForm() {
    const form = document.querySelector("[data-score-form]");
    if (!form) {
      return;
    }

    const inputs = Array.from(form.querySelectorAll(".score-input"));
    const totalElement = form.querySelector("[data-score-total]");
    const errorElement = form.querySelector("[data-score-error]");
    const submitButton = form.querySelector("[data-score-submit]");

    function updateScoreUI() {
      let total = 0;
      let hasInvalidValue = false;
      let hasEmptyValue = false;

      inputs.forEach(function (input) {
        const preview = input.parentElement?.querySelector("[data-score-preview]");
        const parsed = parseSmartScore(input.value);

        if (parsed === null) {
          hasEmptyValue = true;
          if (preview) {
            preview.textContent = "0";
          }
          return;
        }

        if (!Number.isFinite(parsed)) {
          hasInvalidValue = true;
          if (preview) {
            preview.textContent = "Lỗi";
          }
          return;
        }

        total += parsed;
        if (preview) {
          preview.textContent = formatScore(parsed);
        }
      });

      total = Math.round(total * 100) / 100;
      if (totalElement) {
        totalElement.textContent = formatScore(total);
      }

      let errorText = "";
      if (hasInvalidValue) {
        errorText = "Có điểm không hợp lệ.";
      } else if (total > 10) {
        errorText = "Tổng điểm không được vượt quá 10.";
      }

      if (errorElement) {
        errorElement.textContent = errorText;
        errorElement.classList.toggle("hidden", !errorText);
      }

      if (submitButton) {
        submitButton.disabled = Boolean(errorText || hasEmptyValue);
      }

      return !errorText && !hasEmptyValue;
    }

    inputs.forEach(function (input, index) {
      input.addEventListener("input", updateScoreUI);

      input.addEventListener("keydown", function (event) {
        if (event.key !== "Enter") {
          return;
        }

        event.preventDefault();
        const nextInput = inputs[index + 1];

        if (nextInput) {
          nextInput.focus();
          nextInput.select();
          return;
        }

        if (updateScoreUI()) {
          form.requestSubmit(submitButton || undefined);
        }
      });
    });

    form.addEventListener("submit", function (event) {
      if (!updateScoreUI()) {
        event.preventDefault();
      }
    });

    updateScoreUI();

    if (inputs[0]) {
      setTimeout(function () {
        inputs[0].focus();
        inputs[0].select();
      }, 60);
    }

    window.scanScoreUpdateScoreUI = updateScoreUI;
  }

  function initGk1F6Panel() {
    const panel = document.getElementById("gk1Panel");
    if (!panel) {
      return;
    }

    const closeButton = document.getElementById("closeGk1PanelBtn");

    function copyGk1ScoresToGk2() {
      panel.querySelectorAll("[data-gk1-question]").forEach(function (item) {
        const questionNumber = item.dataset.gk1Question;
        const score = item.dataset.gk1Score ?? "";
        const input = document.querySelector(
          `[data-score-question="${questionNumber}"]`
        );

        if (!input) {
          return;
        }

        input.value = score;
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });

      if (typeof window.scanScoreUpdateScoreUI === "function") {
        window.scanScoreUpdateScoreUI();
      }
    }

    function showAndCopy() {
      panel.classList.remove("hidden");
      copyGk1ScoresToGk2();
      panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    function hidePanel() {
      panel.classList.add("hidden");
    }

    document.addEventListener("keydown", function (event) {
      if (event.key !== "F6") {
        return;
      }

      event.preventDefault();
      event.stopPropagation();

      if (panel.classList.contains("hidden")) {
        showAndCopy();
      } else {
        hidePanel();
      }
    });

    closeButton?.addEventListener("click", hidePanel);
  }

  function initEndSessionModal() {
    const modal = document.getElementById("endScoringSessionModal");
    const openButton = document.getElementById("openEndScoringSession");
    const cancelButton = document.getElementById("cancelEndScoringSession");

    if (!modal || !openButton) {
      return;
    }

    function openModal() {
      modal.classList.remove("hidden");
      modal.classList.add("flex");
    }

    function closeModal() {
      modal.classList.add("hidden");
      modal.classList.remove("flex");
    }

    openButton.addEventListener("click", openModal);
    cancelButton?.addEventListener("click", closeModal);

    modal.addEventListener("click", function (event) {
      if (event.target === modal) {
        closeModal();
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        closeModal();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    initScoreForm();
    initGk1F6Panel();
    initEndSessionModal();

    const qrInput = document.getElementById("qrInput");
    if (qrInput) {
      setTimeout(function () {
        qrInput.focus();
      }, 50);
    }
  });
})();
