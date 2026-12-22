/**
 * SportSphere progressive enhancement JavaScript.
 * Core flows work fully without JS; this adds live UX polish.
 */
document.addEventListener("DOMContentLoaded", () => {
  // 1. Mobile navigation toggle
  const navToggle = document.querySelector("[data-nav-toggle]");
  const navMenu = document.querySelector("[data-nav-menu]");
  if (navToggle && navMenu) {
    navToggle.addEventListener("click", () => {
      const isOpen = navMenu.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });
  }

  // 2. Dismissible flash alerts
  document.querySelectorAll("[data-alert-close]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const alert = btn.closest(".alert");
      if (alert) alert.remove();
    });
  });

  // 3. Password visibility toggles
  document.querySelectorAll("[data-pw-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-pw-toggle");
      const input = document.getElementById(targetId);
      if (!input) return;
      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      btn.textContent = showing ? "Show" : "Hide";
    });
  });

  // 4. Live ticket price calculator on event detail page
  const ticketInput = document.getElementById("tickets_count");
  const unitPriceEl = document.getElementById("unit-price");
  const qtyDisplay = document.getElementById("summary-qty");
  const totalDisplay = document.getElementById("summary-total");
  if (ticketInput && unitPriceEl && qtyDisplay && totalDisplay) {
    const unitPrice = parseFloat(unitPriceEl.getAttribute("data-price") || "0");
    const updateSummary = () => {
      const min = parseInt(ticketInput.min || "1", 10);
      const max = parseInt(ticketInput.max || "10", 10);
      let qty = parseInt(ticketInput.value || "1", 10);
      if (Number.isNaN(qty) || qty < min) qty = min;
      if (qty > max) qty = max;
      qtyDisplay.textContent = `${qty} ticket${qty === 1 ? "" : "s"}`;
      totalDisplay.textContent = `$${(qty * unitPrice).toLocaleString("en-US", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })}`;
    };
    ticketInput.addEventListener("input", updateSummary);
    ticketInput.addEventListener("change", updateSummary);
    updateSummary();
  }

  // 5. Confirmation prompts for destructive POST forms
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (e) => {
      const msg = form.getAttribute("data-confirm") || "Are you sure you want to proceed?";
      if (!window.confirm(msg)) {
        e.preventDefault();
      }
    });
  });
});
