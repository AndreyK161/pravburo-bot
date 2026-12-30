import { escapeHtml } from "./utils.js";
import { fetchTags } from "./tags.js";
import { showToast } from "./toast.js";
import { confirmModal, linkModal } from "./modal.js";

export async function loadBroadcastTags() {
  let tags;
  try {
    tags = await fetchTags();
  } catch {
    showToast("Не удалось загрузить теги");
    return;
  }
  const select = document.getElementById("broadcastTag");
  select.innerHTML = ['<option value="">Всем пользователям</option>']
    .concat(tags.map((t) => `<option value="${t.id}">Тег: ${escapeHtml(t.name)}</option>`))
    .join("");
}

function setupPlatformToggle(id) {
  const btn = document.getElementById(id);
  btn.addEventListener("click", () => {
    if (btn.disabled) return;
    const active = btn.dataset.platformToggle === "true";
    btn.dataset.platformToggle = active ? "false" : "true";
  });
}
setupPlatformToggle("broadcastSendTg");
setupPlatformToggle("broadcastSendVk");

function isPlatformActive(id) {
  return document.getElementById(id).dataset.platformToggle === "true";
}

const editor = document.getElementById("broadcastText");

document.getElementById("broadcastBoldBtn").addEventListener("click", () => {
  editor.focus();
  document.execCommand("bold");
});
document.getElementById("broadcastItalicBtn").addEventListener("click", () => {
  editor.focus();
  document.execCommand("italic");
});
document.getElementById("broadcastUnderlineBtn").addEventListener("click", () => {
  editor.focus();
  document.execCommand("underline");
});
document.getElementById("broadcastStrikeBtn").addEventListener("click", () => {
  editor.focus();
  document.execCommand("strikeThrough");
});

const quoteButton = document.getElementById("broadcastQuoteBtn");
function quoteAt(node) {
  const element = node?.nodeType === Node.ELEMENT_NODE ? node : node?.parentElement;
  const quote = element?.closest("blockquote");
  return quote && editor.contains(quote) ? quote : null;
}
// Keep the selection in the editor when the toolbar receives a mouse click.
quoteButton.addEventListener("mousedown", (event) => event.preventDefault());
quoteButton.addEventListener("click", () => {
  const selection = window.getSelection();
  if (!selection?.rangeCount) return;
  const range = selection.getRangeAt(0).cloneRange();
  if (!editor.contains(range.startContainer) || !editor.contains(range.endContainer)) {
    showToast("Выделите текст в редакторе рассылки");
    return;
  }
  const quote = quoteAt(range.startContainer);
  const remove = quote && quote === quoteAt(range.endContainer);
  let block;
  if (remove) {
    block = document.createElement("div");
    block.append(...quote.childNodes);
    quote.replaceWith(block);
  } else {
    if (range.collapsed) {
      showToast("Выделите текст, который нужно оформить цитатой");
      return;
    }
    block = document.createElement("blockquote");
    block.append(range.extractContents());
    // Mixed selections may contain existing quotes; keep a single quote level.
    block.querySelectorAll("blockquote").forEach((nested) => {
      const paragraph = document.createElement("div");
      paragraph.append(...nested.childNodes);
      nested.replaceWith(paragraph);
    });
    range.insertNode(block);
  }
  editor.focus();
  const selected = document.createRange();
  selected.selectNodeContents(block);
  selection.removeAllRanges();
  selection.addRange(selected);
  quoteButton.setAttribute("aria-pressed", String(!remove));
  editor.dispatchEvent(new Event("input", { bubbles: true }));
});
document.addEventListener("selectionchange", () => {
  const selection = window.getSelection();
  quoteButton.setAttribute("aria-pressed", String(!!quoteAt(selection?.anchorNode)));
});

document.getElementById("broadcastLinkBtn").addEventListener("click", async () => {
  const activeSelection = window.getSelection();
  const hasRangeInEditor = activeSelection && activeSelection.rangeCount > 0 && editor.contains(activeSelection.anchorNode);
  const savedRange = hasRangeInEditor ? activeSelection.getRangeAt(0).cloneRange() : null;
  const hasTextSelection = !!savedRange && !savedRange.collapsed;

  const result = await linkModal("", !hasTextSelection);
  if (!result) return;
  const href = /^[a-z][a-z0-9+.-]*:/i.test(result.url) ? result.url : `https://${result.url}`;

  editor.focus();
  const selection = window.getSelection();
  selection.removeAllRanges();
  if (savedRange) {
    selection.addRange(savedRange);
  } else {
    const range = document.createRange();
    range.selectNodeContents(editor);
    range.collapse(false);
    selection.addRange(range);
  }

  if (hasTextSelection) {
    document.execCommand("createLink", false, href);
  } else {
    document.execCommand("insertHTML", false, `<a href="${href.replace(/"/g, "&quot;")}">${escapeHtml(result.label)}</a>`);
  }
});

const DANGEROUS_TAGS = new Set(["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "LINK", "META", "IMG", "SVG"]);

function isSafeUrl(value) {
  return !/^\s*javascript:/i.test(value);
}

function sanitizeHtmlForPaste(html) {
  const template = document.createElement("template");
  template.innerHTML = html;

  const walker = document.createTreeWalker(template.content, NodeFilter.SHOW_ELEMENT);
  const toRemove = [];
  let node = walker.nextNode();
  while (node) {
    if (DANGEROUS_TAGS.has(node.tagName)) {
      toRemove.push(node);
    } else {
      Array.from(node.attributes).forEach((attr) => {
        const isSafeHref = node.tagName === "A" && attr.name === "href" && isSafeUrl(attr.value);
        if (!isSafeHref) node.removeAttribute(attr.name);
      });
    }
    node = walker.nextNode();
  }
  toRemove.forEach((el) => el.remove());

  return template.innerHTML;
}

editor.addEventListener("paste", (e) => {
  e.preventDefault();
  const html = e.clipboardData.getData("text/html");
  if (html) {
    document.execCommand("insertHTML", false, sanitizeHtmlForPaste(html));
  } else {
    document.execCommand("insertText", false, e.clipboardData.getData("text/plain"));
  }
});

// DOM редактора -> текст с HTML-тегами, которые понимает Telegram
// (parse_mode="HTML"). Что не входит в TAG_MAP — просто разворачиваем,
// оставляя только текстовое содержимое, без обёртки.
const TAG_MAP = { B: "b", STRONG: "b", I: "i", EM: "i", U: "u", S: "s", STRIKE: "s", DEL: "s", CODE: "code", PRE: "pre" };

function escapeForTelegram(text) {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function serializeNode(node, insideQuote = false) {
  if (node.nodeType === Node.TEXT_NODE) return escapeForTelegram(node.textContent);
  if (node.nodeType !== Node.ELEMENT_NODE) return "";
  if (node.tagName === "BR") return "\n";

  const isQuote = node.tagName === "BLOCKQUOTE";
  const inner = Array.from(node.childNodes)
    .map((child) => serializeNode(child, insideQuote || isQuote)).join("");
  if (isQuote) {
    // Telegram does not allow nested quote entities. Preserve their text instead.
    if (insideQuote) return `\n${inner}\n`;
    const content = inner.replace(/^\n+|\n+$/g, "");
    return content.trim() ? `\n<blockquote>${content}</blockquote>\n` : "";
  }
  if (insideQuote && ["PRE", "CODE"].includes(node.tagName)) {
    return node.tagName === "PRE" ? `${inner}\n` : inner;
  }

  if (node.tagName === "A") {
    const href = node.getAttribute("href");
    if (!href || !isSafeUrl(href)) return inner;
    // Chrome иногда кладёт <br> (перенос строки) прямо внутрь <a>, если каретка
    // стоит в конце ссылки при нажатии Enter — тогда "\n" становится частью
    // текста ссылки. Выносим ведущие/замыкающие переносы за пределы тега.
    const [, lead, core, trail] = inner.match(/^(\s*)([\s\S]*?)(\s*)$/);
    return core ? `${lead}<a href="${escapeForTelegram(href)}">${core}</a>${trail}` : inner;
  }

  const tag = TAG_MAP[node.tagName];
  if (tag) return `<${tag}>${inner}</${tag}>`;

  // div/p из переносов строк в contenteditable — просто перевод строки после содержимого.
  return ["DIV", "P"].includes(node.tagName) ? `${inner}\n` : inner;
}

export function editorToTelegramHtml() {
  return Array.from(editor.childNodes)
    .map((node) => serializeNode(node))
    .join("")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

const broadcastImageInput = document.getElementById("broadcastImage");
const broadcastButtons = document.getElementById("broadcastButtons");
document.getElementById("broadcastAddButton").addEventListener("click", () => {
  const row = document.createElement("div");
  row.dataset.broadcastButton = "";
  row.className = "flex flex-wrap items-center gap-2";
  row.innerHTML = `
    <input data-button-text type="text" aria-label="Текст кнопки" placeholder="Текст кнопки" class="border rounded-md px-2 py-1.5 text-sm flex-1 min-w-40">
    <input data-button-url type="url" aria-label="Ссылка кнопки" placeholder="https://..." class="border rounded-md px-2 py-1.5 text-sm flex-1 min-w-40">
    <button data-button-remove type="button" aria-label="Удалить кнопку" class="border rounded-md px-2 py-1.5 text-sm">Удалить</button>
  `;
  row.querySelector("[data-button-remove]").addEventListener("click", () => row.remove());
  broadcastButtons.append(row);
  row.querySelector("[data-button-text]").focus();
});
const broadcastImagePreview = document.getElementById("broadcastImagePreview");
broadcastImageInput.addEventListener("change", () => {
  const file = broadcastImageInput.files[0];
  if (!file) {
    broadcastImagePreview.classList.add("hidden");
    broadcastImagePreview.src = "";
    return;
  }
  broadcastImagePreview.src = URL.createObjectURL(file);
  broadcastImagePreview.classList.remove("hidden");
});

const broadcastType = document.getElementById("broadcastType");
const broadcastVideo = document.getElementById("broadcastVideo");
const broadcastVideoPreview = document.getElementById("broadcastVideoPreview");
const broadcastVideoStatus = document.getElementById("broadcastVideoStatus");
let videoUrl = null;
let videoReady = false;
let videoError = "";

function updateBroadcastType() {
  const circle = broadcastType.value === "video_note";
  const hasVideo = broadcastType.value !== "message";
  document.getElementById("broadcastTextSection").classList.toggle("hidden", circle);
  document.getElementById("broadcastImageSection").classList.toggle("hidden", hasVideo);
  document.getElementById("broadcastVideoSection").classList.toggle("hidden", !hasVideo);
  for (const id of ["broadcastSendTg", "broadcastSendVk"]) {
    const toggle = document.getElementById(id);
    toggle.disabled = hasVideo;
    if (hasVideo) toggle.dataset.platformToggle = id === "broadcastSendTg" ? "true" : "false";
    toggle.classList.toggle("opacity-50", hasVideo);
  }
  if (!hasVideo) broadcastVideoPreview.pause();
  broadcastVideoPreview.style.borderRadius = circle ? "50%" : "12px";
  broadcastVideoPreview.style.objectFit = circle ? "cover" : "contain";
  document.getElementById("broadcastVideoLabel").textContent = circle ? "Видео для кружка:" : "Видео:";
  document.getElementById("broadcastVideoHint").textContent = circle
    ? "Квадратный MP4, до 60 секунд и 50 МБ. Telegram покажет его кружком, без подписи. Важные детали держите ближе к центру."
    : "MP4 (H.264, звук AAC или без звука), до 50 МБ. Подходит вертикальное и горизонтальное видео. Текст выше станет подписью — до 1024 символов. Ограничения в 60 секунд нет.";
  if (broadcastVideoPreview.readyState >= 1) refreshVideoMetadata();
}
broadcastType.addEventListener("change", updateBroadcastType);

broadcastVideo.addEventListener("change", () => {
  broadcastVideoPreview.pause();
  if (videoUrl) URL.revokeObjectURL(videoUrl);
  videoUrl = null;
  videoReady = false;
  videoError = "";
  broadcastVideoPreview.removeAttribute("src");
  broadcastVideoPreview.load();
  broadcastVideoPreview.classList.add("hidden");
  const file = broadcastVideo.files[0];
  broadcastVideoStatus.textContent = "";
  if (!file) return;
  if (!/\.mp4$/i.test(file.name) || file.size > 50_000_000) {
    videoError = "Выберите MP4 не больше 50 МБ";
    broadcastVideoStatus.textContent = videoError;
    return;
  }
  broadcastVideoStatus.textContent = "Проверяем размер кадра и длительность…";
  videoUrl = URL.createObjectURL(file);
  broadcastVideoPreview.src = videoUrl;
  broadcastVideoPreview.classList.remove("hidden");
});
function refreshVideoMetadata() {
  if (!videoUrl) return;
  const {videoWidth: width, videoHeight: height, duration} = broadcastVideoPreview;
  const circle = broadcastType.value === "video_note";
  videoReady = width > 0 && height > 0 && Number.isFinite(duration) && duration > 0 && (!circle || (width === height && duration <= 60.001));
  videoError = videoReady ? "" : "Нужно квадратное видео до 60 секунд. Экспортируйте его из Luma.";
  broadcastVideoStatus.textContent = videoReady
    ? `${width} × ${height} · ${duration.toFixed(1)} сек. · ${(broadcastVideo.files[0].size / 1_000_000).toFixed(1)} МБ. Формат дополнительно проверится перед отправкой.`
    : videoError;
}
broadcastVideoPreview.addEventListener("loadedmetadata", refreshVideoMetadata);
broadcastVideoPreview.addEventListener("error", () => {
  if (!videoUrl) return;
  videoReady = false;
  videoError = "Браузер не смог открыть видео. Экспортируйте MP4 (H.264) из Luma.";
  broadcastVideoStatus.textContent = videoError;
});
document.getElementById("broadcastTestTagBtn").addEventListener("click", () => {
  const select = document.getElementById("broadcastTag");
  const option = Array.from(select.options).find((item) => item.textContent.trim() === "Тег: Разраб");
  if (!option) { showToast("Тег «Разраб» не найден. Создайте его и назначьте своему аккаунту."); return; }
  select.value = option.value;
  showToast("Выбран тег «Разраб». Нажмите «Отправить рассылку» для теста.");
});

function broadcastValidationError(text) {
  if (broadcastType.value !== "message") {
    if (!broadcastVideo.files[0]) return "Загрузите видео";
    if (!videoReady) return videoError || "Дождитесь проверки видео";
    return "";
  }
  return text ? "" : "Введите текст сообщения";
}

function buildBroadcastFormData() {
  const circle = broadcastType.value === "video_note";
  const text = circle ? "" : editorToTelegramHtml();
  const tagId = document.getElementById("broadcastTag").value;
  const sendTg = isPlatformActive("broadcastSendTg");
  const sendVk = isPlatformActive("broadcastSendVk");
  const imageFile = broadcastType.value !== "message" ? null : (broadcastImageInput.files[0] ?? null);

  const formData = new FormData();
  formData.append("text", text);
  formData.append("message_type", broadcastType.value);
  if (broadcastType.value !== "message" && broadcastVideo.files[0]) formData.append("video_note", broadcastVideo.files[0]);
  if (tagId) formData.append("tag_id", tagId);
  formData.append("send_tg", sendTg);
  formData.append("send_vk", sendVk);
  if (imageFile) formData.append("image", imageFile);
  const buttons = Array.from(broadcastButtons.children).map((row) => ({
    text: row.querySelector("[data-button-text]").value.trim(),
    url: row.querySelector("[data-button-url]").value.trim(),
  })).filter((button) => button.text || button.url);
  formData.append("buttons", JSON.stringify(buttons));
  return { text, tagId, sendTg, sendVk, formData };
}

function targetLabelFor(tagId) {
  return tagId
    ? document.getElementById("broadcastTag").selectedOptions[0].textContent
    : "всем пользователям";
}

function platformsLabelFor(sendTg, sendVk) {
  if (sendTg && sendVk) return "Telegram + VK";
  if (sendVk) return "VK";
  return "Telegram";
}

function clearBroadcastForm() {
  editor.innerHTML = "";
  broadcastButtons.replaceChildren();
  broadcastImageInput.value = "";
  broadcastImagePreview.classList.add("hidden");
  broadcastImagePreview.src = "";
  broadcastVideo.value = "";
  broadcastVideo.dispatchEvent(new Event("change"));
  broadcastType.value = "message";
  updateBroadcastType();
}

document.getElementById("broadcastSendBtn").addEventListener("click", async () => {
  const { text, tagId, sendTg, sendVk, formData } = buildBroadcastFormData();
  const resultEl = document.getElementById("broadcastResult");

  const validationError = broadcastValidationError(text);
  if (validationError) {
    resultEl.textContent = validationError;
    resultEl.className = "text-sm text-red-600";
    return;
  }
  if (!sendTg && !sendVk) {
    resultEl.textContent = "Выберите хотя бы одну платформу (Telegram или VK)";
    resultEl.className = "text-sm text-red-600";
    return;
  }

  const confirmed = await confirmModal(
    `Отправить рассылку ${targetLabelFor(tagId)} (${platformsLabelFor(sendTg, sendVk)})?\n\nЭто действие необратимо.`,
    "Отправить"
  );
  if (!confirmed) return;

  const btn = document.getElementById("broadcastSendBtn");
  btn.disabled = true;
  btn.textContent = "Отправка...";
  resultEl.textContent = "";

  try {
    const res = await fetch("/api/broadcast", { method: "POST", body: formData });
    const data = await res.json().catch(() => ({ detail: res.status === 413
      ? "Файл превышает лимит загрузки сервера. Уменьшите видео или попросите администратора увеличить лимит."
      : "Сервер не смог обработать запрос. Проверьте соединение и статус рассылки." }));
    if (!res.ok) {
      resultEl.className = "text-sm text-red-600";
      resultEl.textContent = data.detail ?? "Не удалось отправить рассылку";
      btn.disabled = false;
      btn.textContent = "Отправить рассылку";
      return;
    }

    clearBroadcastForm();
    resultEl.className = "text-sm text-gray-700";
    await pollBroadcastStatus(data.broadcast_id, resultEl);
  } catch {
    showToast("Не удалось отправить рассылку: ошибка сети");
  } finally {
    btn.disabled = false;
    btn.textContent = "Отправить рассылку";
  }
});

document.getElementById("broadcastScheduleBtn").addEventListener("click", async () => {
  const { text, tagId, sendTg, sendVk, formData } = buildBroadcastFormData();
  const resultEl = document.getElementById("broadcastResult");
  const scheduleAtInput = document.getElementById("broadcastScheduleAt");

  const validationError = broadcastValidationError(text);
  if (validationError) {
    resultEl.textContent = validationError;
    resultEl.className = "text-sm text-red-600";
    return;
  }
  if (!sendTg && !sendVk) {
    resultEl.textContent = "Выберите хотя бы одну платформу (Telegram или VK)";
    resultEl.className = "text-sm text-red-600";
    return;
  }
  if (!scheduleAtInput.value) {
    resultEl.textContent = "Укажите дату и время отправки";
    resultEl.className = "text-sm text-red-600";
    return;
  }

  const scheduledDate = new Date(scheduleAtInput.value);
  if (Number.isNaN(scheduledDate.getTime()) || scheduledDate <= new Date()) {
    resultEl.textContent = "Время рассылки должно быть в будущем";
    resultEl.className = "text-sm text-red-600";
    return;
  }
  formData.append("scheduled_at", scheduledDate.toISOString());

  const confirmed = await confirmModal(
    `Запланировать рассылку ${targetLabelFor(tagId)} (${platformsLabelFor(sendTg, sendVk)}) на ${scheduledDate.toLocaleString("ru-RU")}?`,
    "Запланировать"
  );
  if (!confirmed) return;

  const btn = document.getElementById("broadcastScheduleBtn");
  btn.disabled = true;
  resultEl.textContent = "";

  try {
    const res = await fetch("/api/broadcast/schedule", { method: "POST", body: formData });
    const data = await res.json().catch(() => ({ detail: res.status === 413
      ? "Файл превышает лимит загрузки сервера. Уменьшите видео или попросите администратора увеличить лимит."
      : "Сервер не смог обработать запрос. Проверьте соединение и статус рассылки." }));
    if (!res.ok) {
      resultEl.className = "text-sm text-red-600";
      resultEl.textContent = data.detail ?? "Не удалось запланировать рассылку";
      return;
    }

    clearBroadcastForm();
    scheduleAtInput.value = "";
    resultEl.className = "text-sm text-gray-700";
    resultEl.textContent = "Рассылка запланирована.";
    await loadScheduledBroadcasts();
  } catch {
    showToast("Не удалось запланировать рассылку: ошибка сети");
  } finally {
    btn.disabled = false;
  }
});

const STATUS_LABELS = {
  pending: "Ожидает",
  sending: "Отправляется",
  done: "Готово",
  cancelled: "Отменена",
};

export async function loadScheduledBroadcasts() {
  const tbody = document.getElementById("scheduledBroadcastsBody");
  const emptyEl = document.getElementById("scheduledBroadcastsEmpty");
  let items;
  try {
    const res = await fetch("/api/broadcast/scheduled");
    items = await res.json();
  } catch {
    return;
  }

  emptyEl.classList.toggle("hidden", items.length > 0);
  tbody.innerHTML = items
    .map((item) => {
      const when = new Date(item.scheduled_at).toLocaleString("ru-RU");
      const target = item.tag_name ? `Тег: ${escapeHtml(item.tag_name)}` : "Всем";
      const platforms = platformsLabelFor(item.send_tg, item.send_vk);
      const preview = escapeHtml(item.video_note_filename ? `${item.video_is_round === false ? "Видео" : "Кружок"}: ${item.video_note_filename}` : item.text).slice(0, 60);
      const statusLabel = STATUS_LABELS[item.status] ?? item.status;
      const progress = item.total != null ? ` (${item.sent + item.blocked + item.failed}/${item.total})` : "";
      const cancelBtn =
        item.status === "pending"
          ? `<button data-cancel-id="${item.id}" class="text-red-600 text-xs">Отменить</button>`
          : "";
      return `<tr class="border-t">
        <td class="py-1 pr-2 whitespace-nowrap">${when}</td>
        <td class="py-1 pr-2">${target}</td>
        <td class="py-1 pr-2">${platforms}</td>
        <td class="py-1 pr-2">${preview}</td>
        <td class="py-1 pr-2">${statusLabel}${progress}</td>
        <td class="py-1">${cancelBtn}</td>
      </tr>`;
    })
    .join("");

  tbody.querySelectorAll("[data-cancel-id]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const confirmed = await confirmModal("Отменить запланированную рассылку?", "Отменить");
      if (!confirmed) return;
      try {
        const res = await fetch(`/api/broadcast/scheduled/${btn.dataset.cancelId}`, { method: "DELETE" });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          showToast(data.detail ?? "Не удалось отменить рассылку");
          return;
        }
        await loadScheduledBroadcasts();
      } catch {
        showToast("Не удалось отменить рассылку: ошибка сети");
      }
    });
  });
}

async function pollBroadcastStatus(broadcastId, resultEl) {
  while (true) {
    let progress;
    try {
      const res = await fetch(`/api/broadcast/${broadcastId}`);
      progress = await res.json();
    } catch {
      resultEl.textContent = "Рассылка запущена, но не удалось получить статус (ошибка сети).";
      return;
    }

    resultEl.textContent = progress.done
      ? `Готово: доставлено ${progress.sent} из ${progress.total}, заблокировали бота ${progress.blocked}, ошибок ${progress.failed}.`
      : `Отправка... ${progress.sent + progress.blocked + progress.failed} из ${progress.total}`;

    if (progress.errors?.length) {
      resultEl.textContent += ` Причина: ${progress.errors.join("; ")}`;
    }
    if (progress.done) return;
    await new Promise((r) => setTimeout(r, 2000));
  }
}
