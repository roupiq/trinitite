const conversation = document.querySelector("#conversation");
const input = document.querySelector("#chat-input");
const form = document.querySelector("#chat-form");
const sourceList = document.querySelector("#source-list");
const filter = document.querySelector("#article-filter");
const articleTitle = document.querySelector("#article-title");
const articleExcerpt = document.querySelector("#article-excerpt");
const articleSource = document.querySelector("#article-source");
const sourceCount = document.querySelector("#source-count");
const backendStatus = document.querySelector("#backend-status");
let articles = [];
let searchTimer;

async function requestJson(path, options) {
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || `Request failed (${response.status})`);
  return payload;
}

function showArticle(article) {
  articleTitle.textContent = article.section || article.title;
  articleExcerpt.textContent = article.text;
  articleSource.textContent = article.source;
  sourceList.querySelectorAll(".source-card").forEach((card) => {
    card.classList.toggle("selected", card.dataset.article === article.id);
  });
}

function renderArticles(matches) {
  articles = matches;
  sourceList.replaceChildren();
  sourceCount.textContent = String(matches.length);
  if (!matches.length) {
    const empty = document.createElement("p");
    empty.className = "source-empty";
    empty.textContent = filter.value.trim()
      ? "No matching local articles."
      : "Search results will appear here after you ask a question.";
    sourceList.append(empty);
    return;
  }

  for (const article of matches) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "source-card";
    card.dataset.article = article.id;

    const type = document.createElement("span");
    type.className = "source-type";
    type.textContent = "LOCAL FILE";
    const title = document.createElement("span");
    title.className = "source-title";
    title.textContent = article.section || article.title;
    const meta = document.createElement("span");
    meta.className = "source-meta";
    meta.textContent = article.source;
    const matched = document.createElement("span");
    matched.className = "source-match";
    matched.textContent = "MATCHED LOCAL PASSAGE ↗";
    card.append(type, title, meta, matched);
    card.addEventListener("click", () => showArticle(article));
    sourceList.append(card);
  }
  showArticle(matches[0]);
}

function appendMessage(role, text, matches = []) {
  const message = document.createElement("div");
  message.className = `message ${role === "user" ? "user-message" : "assistant-message"}`;
  const avatar = document.createElement("div");
  avatar.className = `avatar ${role === "user" ? "user-avatar" : "assistant-avatar"}`;
  avatar.textContent = role === "user" ? "OP" : "⌕";

  const content = document.createElement("div");
  const meta = document.createElement("div");
  meta.className = "message-meta";
  meta.textContent = role === "user" ? "YOU · NOW" : "LOCAL SEARCH · NOT AN LLM ANSWER";
  content.append(meta);

  const body = document.createElement(role === "user" ? "div" : "p");
  if (role === "user") body.className = "message-bubble";
  body.textContent = text;
  content.append(body);

  if (role === "assistant" && matches.length) {
    const citations = document.createElement("div");
    citations.className = "citation-row";
    matches.forEach((article, index) => {
      const citation = document.createElement("button");
      citation.type = "button";
      citation.className = "citation";
      citation.textContent = `[S${index + 1}] ${article.section || article.title} ↗`;
      citation.addEventListener("click", () => showArticle(article));
      citations.append(citation);
    });
    content.append(citations);
  }
  if (role === "assistant") {
    const note = document.createElement("div");
    note.className = "answer-note";
    note.textContent = "ⓘ Search excerpts only. Connect an LLM agent for a generated answer.";
    content.append(note);
  }
  message.append(avatar, content);
  conversation.append(message);
  conversation.scrollTop = conversation.scrollHeight;
}

async function searchArticles(query) {
  const params = new URLSearchParams({ query });
  const response = await requestJson(`/api/articles?${params}`);
  renderArticles(response.articles);
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  appendMessage("user", text);
  input.value = "";
  const sendButton = form.querySelector(".send-button");
  sendButton.disabled = true;
  try {
    const response = await requestJson("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });
    renderArticles(response.articles);
    appendMessage("assistant", response.answer, response.articles);
  } catch (error) {
    appendMessage("assistant", `Local backend error: ${error.message}`);
  } finally {
    sendButton.disabled = false;
    input.focus();
  }
});

document.querySelectorAll(".prompt-chip").forEach((button) => {
  button.addEventListener("click", () => {
    input.value = button.dataset.prompt;
    input.focus();
  });
});

document.querySelector("#new-chat").addEventListener("click", () => {
  conversation.replaceChildren();
  const empty = document.createElement("div");
  empty.className = "empty-conversation";
  const icon = document.createElement("span");
  icon.textContent = "✳";
  const heading = document.createElement("strong");
  heading.textContent = "Search your local knowledge";
  const description = document.createElement("p");
  description.textContent = "Ask a question to find matching passages in files stored on this device.";
  empty.append(icon, heading, description);
  conversation.append(empty);
  input.focus();
});

filter.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    const query = filter.value.trim();
    if (!query) {
      renderArticles([]);
      return;
    }
    searchArticles(query).catch((error) => {
      renderArticles([]);
      backendStatus.textContent = `Search failed: ${error.message}`;
    });
  }, 180);
});

document.querySelector("#focus-incident").addEventListener("click", () => {
  document.querySelector(".incident-marker").focus();
});

document.querySelector(".incident-marker").addEventListener("click", () => {
  document.querySelector(".incident-row").classList.toggle("incident-highlight");
});

document.querySelectorAll(".map-zoom-controls button").forEach((button) => {
  button.addEventListener("click", () => {
    const map = document.querySelector(".map-art");
    const current = Number(map.dataset.zoom || "1");
    const next = button.textContent === "+" ? Math.min(current + 0.1, 1.5) : Math.max(current - 0.1, 0.8);
    map.dataset.zoom = String(next);
    map.style.transform = `scale(${next})`;
  });
});

requestJson("/api/health")
  .then((health) => {
    backendStatus.textContent = health.llm_connected
      ? "Local agent connected"
      : "Local search connected · no LLM";
  })
  .catch(() => {
    backendStatus.textContent = "Local backend unavailable";
  });
