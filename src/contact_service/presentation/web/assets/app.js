const form = document.querySelector("#contact-form");
const submitButton = document.querySelector("#submit-button");
const formAlert = document.querySelector("#form-alert");
const resultPanel = document.querySelector("#result-panel");
const newRequestButton = document.querySelector("#new-request");
const commentInput = document.querySelector("#comment");
const commentCounter = document.querySelector("#comment-counter");
const copyReferenceButton = document.querySelector("#copy-reference");
const serviceState = document.querySelector("#service-state");
const fieldNames = ["name", "phone", "email", "comment"];

let idempotencyKey = null;

function createIdempotencyKey() {
  const randomPart = crypto.randomUUID
    ? crypto.randomUUID()
    : `${Date.now()}-${crypto.getRandomValues(new Uint32Array(2)).join("-")}`;
  return `landing-${randomPart}`;
}

const statusLabels = {
  completed: "Завершён",
  unavailable: "Временно недоступен",
  pending: "Ожидает",
  sent: "Письмо отправлено",
  retry_scheduled: "Повтор запланирован",
  failed: "Не отправлено",
};

function setServiceState(state, text) {
  serviceState.classList.remove("is-online", "is-offline");
  serviceState.classList.add(state);
  serviceState.querySelector("span:last-child").textContent = text;
}

async function checkService() {
  try {
    const response = await fetch("/api/health/live", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("Service unavailable");
    setServiceState("is-online", "Сервис доступен");
  } catch {
    setServiceState("is-offline", "Сервис недоступен");
  }
}

function updateCommentCounter() {
  commentCounter.textContent = `${commentInput.value.length} / 4000`;
}

function clearErrors() {
  formAlert.hidden = true;
  formAlert.textContent = "";
  for (const name of fieldNames) {
    const input = form.elements[name];
    input.removeAttribute("aria-invalid");
    document.querySelector(`#${name}-error`).textContent = "";
  }
}

function showFieldError(name, message) {
  if (!fieldNames.includes(name)) return;
  const input = form.elements[name];
  input.setAttribute("aria-invalid", "true");
  document.querySelector(`#${name}-error`).textContent = message;
}

function validateForm() {
  clearErrors();
  let valid = true;
  const messages = {
    name: "Укажите имя длиной от 2 символов.",
    phone: "Введите номер с кодом страны, например +7 999 123-45-67.",
    email: "Укажите корректный email для ответа.",
    comment: "Расскажите о задаче хотя бы в 10 символах.",
  };

  for (const name of fieldNames) {
    const input = form.elements[name];
    if (!input.checkValidity()) {
      showFieldError(name, messages[name]);
      valid = false;
    }
  }

  if (!valid) {
    form.querySelector("[aria-invalid='true']")?.focus();
  }
  return valid;
}

function setLoading(loading) {
  submitButton.disabled = loading;
  submitButton.classList.toggle("is-loading", loading);
  submitButton.setAttribute("aria-busy", String(loading));
}

function problemMessage(problem, response) {
  if (response.status === 429) {
    const retryAfter = response.headers.get("Retry-After");
    return retryAfter
      ? `Слишком много запросов. Повторите через ${retryAfter} сек.`
      : "Слишком много запросов. Попробуйте немного позже.";
  }
  if (response.status === 503) {
    return "Сервис временно не может принять заявку. Попробуйте ещё раз через несколько минут.";
  }
  if (response.status >= 500) {
    return "Неожиданная ошибка сервиса. Мы уже можем найти её по номеру запроса.";
  }
  return problem?.detail || "Проверьте заполненные поля и попробуйте ещё раз.";
}

function applyServerErrors(problem) {
  if (!Array.isArray(problem?.errors)) return;
  for (const error of problem.errors) {
    const name = String(error.field || "").split(".").pop();
    showFieldError(name, error.message || "Проверьте значение.");
  }
}

function presentResult(data) {
  const status = data.status;
  resultPanel.className = `result-panel is-${status}`;
  document.querySelector("#result-id").textContent = data.id;
  document.querySelector("#result-ai").textContent = statusLabels[data.ai.status] || data.ai.status;
  document.querySelector("#result-delivery").textContent =
    statusLabels[data.delivery.status] || data.delivery.status;
  document.querySelector("#result-message").textContent = data.message;

  const copy = {
    accepted: ["Заявка принята", "Спасибо! Всё отправлено.", "✓"],
    processing: ["Заявка в обработке", "Спасибо! Доставка будет повторена.", "↻"],
    partial: ["Заявка сохранена", "Спасибо! Сообщение уже у нас.", "✓"],
  }[status] || ["Заявка сохранена", "Спасибо! Сообщение принято.", "✓"];

  document.querySelector("#result-kicker").textContent = copy[0];
  document.querySelector("#result-title").textContent = copy[1];
  document.querySelector("#result-icon").textContent = copy[2];
  form.hidden = true;
  resultPanel.hidden = false;
  resultPanel.focus();
}

async function submitContact(event) {
  event.preventDefault();
  if (!validateForm()) return;

  const payload = Object.fromEntries(
    fieldNames.map((name) => [name, String(form.elements[name].value).trim()]),
  );
  idempotencyKey ||= createIdempotencyKey();
  setLoading(true);

  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 45000);
  try {
    const response = await fetch("/api/contact", {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey,
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      applyServerErrors(body);
      throw new Error(problemMessage(body, response));
    }
    presentResult(body.data);
  } catch (error) {
    const message =
      error.name === "AbortError"
        ? "Ответ занимает больше обычного. Повторите отправку — заявка не продублируется."
        : error.message || "Не удалось связаться с сервисом. Проверьте соединение.";
    formAlert.textContent = message;
    formAlert.hidden = false;
    formAlert.focus();
  } finally {
    window.clearTimeout(timeout);
    setLoading(false);
  }
}

function resetForm() {
  form.reset();
  clearErrors();
  updateCommentCounter();
  idempotencyKey = null;
  resultPanel.hidden = true;
  form.hidden = false;
  form.elements.name.focus();
}

async function copyReference() {
  const reference = document.querySelector("#result-id").textContent;
  try {
    await navigator.clipboard.writeText(reference);
    copyReferenceButton.querySelector("span").textContent = "Скопировано";
    window.setTimeout(() => {
      copyReferenceButton.querySelector("span").textContent = "Копировать";
    }, 1600);
  } catch {
    copyReferenceButton.querySelector("span").textContent = "Выделите номер";
  }
}

form.addEventListener("submit", submitContact);
commentInput.addEventListener("input", updateCommentCounter);
newRequestButton.addEventListener("click", resetForm);
copyReferenceButton.addEventListener("click", copyReference);
updateCommentCounter();
checkService();
