"use strict";

document.addEventListener("DOMContentLoaded", function () {
  var navToggle = document.querySelector(".nav-toggle");
  var primaryNav = document.getElementById("primary-navigation");
  var inquiryForm = document.getElementById("inquiry-form");
  var emailInput = document.getElementById("client-email");
  var formFeedback = document.getElementById("form-feedback");
  var yearNode = document.getElementById("current-year");

  if (yearNode) {
    yearNode.textContent = String(new Date().getFullYear());
  }

  if (navToggle && primaryNav) {
    navToggle.addEventListener("click", function () {
      var isOpen = primaryNav.classList.toggle("is-open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });

    primaryNav.addEventListener("click", function (event) {
      if (event.target && event.target.classList.contains("nav-link")) {
        primaryNav.classList.remove("is-open");
        navToggle.setAttribute("aria-expanded", "false");
      }
    });
  }

  if (inquiryForm && emailInput && formFeedback) {
    inquiryForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var value = emailInput.value.trim();
      var isValid = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);

      if (!isValid) {
        formFeedback.textContent = "Please enter a valid email address.";
        emailInput.focus();
        return;
      }

      formFeedback.textContent = "Thank you. Your private salon request has been recorded.";
      inquiryForm.reset();
    });
  }
});
