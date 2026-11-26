"use strict";

const loginForm = document.querySelector("#login-form");

document.querySelectorAll("[data-password-toggle]").forEach((toggle) => {
  const passwordInput = document.getElementById(toggle.getAttribute("aria-controls"));
  toggle.addEventListener("click", () => {
    const isVisible = passwordInput.type === "text";
    passwordInput.type = isVisible ? "password" : "text";
    toggle.textContent = isVisible ? "Mostrar" : "Ocultar";
    toggle.setAttribute("aria-label", isVisible ? "Mostrar contraseña" : "Ocultar contraseña");
    toggle.setAttribute("aria-pressed", String(!isVisible));
  });
});

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const errorMessage = document.querySelector("#login-error");
  const submitButton = loginForm.querySelector("button[type='submit']");
  const labelSpan = submitButton.querySelector("span");
  errorMessage.hidden = true;
  submitButton.disabled = true;
  labelSpan.textContent = "Verificando…";

  try {
    const response = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: loginForm.elements.username.value.trim(),
        password: loginForm.elements.password.value,
      }),
    });

    if (!response.ok) {
      errorMessage.textContent = response.status === 401
        ? "Usuario o contraseña incorrectos."
        : response.status === 403
          ? "Acceso restringido a cuentas de administrador."
          : "No se pudo iniciar sesión. Intenta de nuevo.";
      errorMessage.hidden = false;
      return;
    }

    window.location.assign("/dashboard");
  } catch {
    errorMessage.textContent = "No se pudo conectar con el servidor.";
    errorMessage.hidden = false;
  } finally {
    submitButton.disabled = false;
    labelSpan.textContent = "Ingresar al panel";
  }
});
