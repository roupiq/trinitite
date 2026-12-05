const articles = {
  power: {
    title: "Power outage: what to do",
    excerpt:
      "Check for immediate hazards. Keep clear of damaged electrical equipment and report dangerous situations to the appropriate emergency service.",
    source: "Poradnik bezpieczeństwa",
  },
  safety: {
    title: "Electrical hazards and downed lines",
    excerpt:
      "Never approach a fallen power line. Keep others away from the area and contact emergency services or the utility operator.",
    source: "RCB · Bezpieczeństwo",
  },
  shelter: {
    title: "Preparing a temporary shelter",
    excerpt:
      "Check exits, lighting, access to drinking water, and the needs of people requiring assistance before opening a temporary shelter.",
    source: "Poradnik bezpieczeństwa",
  },
};

const conversation = document.querySelector("#conversation");
const input = document.querySelector("#chat-input");
const form = document.querySelector("#chat-form");
const sourceList = document.querySelector("#source-list");
const filter = document.querySelector("#article-filter");
const articleTitle = document.querySelector("#article-title");
const articleExcerpt = document.querySelector("#article-excerpt");
const articleSource = document.querySelector("#article-source");

function showArticle(id) {
  const article = articles[id];
  if (!article) return;
  articleTitle.textContent = article.title;
  articleExcerpt.textContent = article.excerpt;
  articleSource.textContent = article.source;
  document.querySelectorAll(".source-card").forEach((card) => {
    card.classList.toggle("selected", card.dataset.article === id);
  });
}

function appendMessage(role, text) {
  const message = document.createElement("div");
  message.className = `message ${role === "user" ? "user-message" : "assistant-message"}`;
  const avatar = document.createElement("div");
  avatar.className = `avatar ${role === "user" ? "user-avatar" : "assistant-avatar"}`;
  avatar.textContent = role === "user" ? "OP" : "✳";

  const content = document.createElement("div");
  const meta = document.createElement("div");
  meta.className = "message-meta";
  meta.textContent = role === "user" ? "YOU · NOW" : "DEMO RESPONSE · NOT FROM AGENT";
  content.append(meta);

  const body = document.createElement(role === "user" ? "div" : "p");
  if (role === "user") body.className = "message-bubble";
  body.textContent = text;
  content.append(body);

  if (role === "assistant") {
    const note = document.createElement("div");
    note.className = "answer-note";
    note.textContent = "ⓘ This UI preview is not connected to the agent; no advice was generated.";
    content.append(note);
  }
  message.append(avatar, content);
  conversation.append(message);
  conversation.scrollTop = conversation.scrollHeight;
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  appendMessage("user", text);
  appendMessage(
    "assistant",
    "This is a visual prototype. Connect this chat to the local agent backend to receive a grounded answer with matching local sources.",
  );
  input.value = "";
  input.focus();
});

document.querySelectorAll(".source-card, .citation").forEach((button) => {
  button.addEventListener("click", () => showArticle(button.dataset.article));
});

document.querySelectorAll(".prompt-chip").forEach((button) => {
  button.addEventListener("click", () => {
    input.value = button.dataset.prompt;
    input.focus();
  });
});

document.querySelector("#new-chat").addEventListener("click", () => {
  conversation.replaceChildren();
  input.focus();
});

filter.addEventListener("input", () => {
  const query = filter.value.trim().toLocaleLowerCase();
  const cards = [...document.querySelectorAll(".source-card")];
  sourceList.classList.toggle("show-all", query.length > 0);
  cards.forEach((card) => {
    card.hidden = !card.textContent.toLocaleLowerCase().includes(query);
  });
});

document.querySelector("#focus-incident").addEventListener("click", () => {
  document.querySelector(".incident-marker").focus();
});

document.querySelector(".incident-marker").addEventListener("click", () => {
  const summary = document.querySelector(".incident-row");
  summary.classList.toggle("incident-highlight");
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
