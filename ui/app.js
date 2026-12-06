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
const modelBadge = document.querySelector("#model-badge");
const modelCaption = document.querySelector("#model-caption");
const mapArt = document.querySelector("#map-art");
const roadLayer = document.querySelector("#osm-road-layer");
const routeLine = document.querySelector("#route-line");
const routeOriginMarker = document.querySelector("#route-origin-marker");
const routeDestinationMarker = document.querySelector("#route-destination-marker");
const routeDetails = document.querySelector("#route-details");
let articles = [];
let searchTimer;
let activeModel = "llama3.2:1b";
let mapBounds;
const SVG_NS = "http://www.w3.org/2000/svg";

async function requestJson(path, options) {
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) {
    const error = new Error(payload.error || `Request failed (${response.status})`);
    error.payload = payload;
    throw error;
  }
  return payload;
}

function articleSourceHref(article) {
  return `/api/source/${encodeURIComponent(article.id)}`;
}

function showArticle(article) {
  articleTitle.textContent = article.title || article.section;
  articleExcerpt.textContent = article.text;
  articleSource.textContent = article.source_url || article.title || article.source;
  articleSource.href = articleSourceHref(article);
  articleSource.target = "_blank";
  articleSource.rel = "noopener noreferrer";
  sourceList.querySelectorAll(".source-card").forEach((card) => {
    card.classList.toggle("selected", card.dataset.article === article.id);
  });
}

function appendAnswerWithCitations(body, text, matches) {
  const articlesByCitation = new Map(
    matches.map((article, index) => [
      article.citation || `[S${index + 1}]`,
      article,
    ]),
  );
  const marker = /\[S\d+\]/g;
  let cursor = 0;
  for (const citation of text.matchAll(marker)) {
    body.append(document.createTextNode(text.slice(cursor, citation.index)));
    const article = articlesByCitation.get(citation[0]);
    if (!article) {
      body.append(document.createTextNode(citation[0]));
    } else {
      const reference = document.createElement("a");
      reference.className = "answer-inline-citation";
      reference.href = articleSourceHref(article);
      reference.target = "_blank";
      reference.rel = "noopener noreferrer";
      reference.textContent = citation[0];
      reference.setAttribute("aria-label", `Open source ${citation[0]}`);
      body.append(reference);
    }
    cursor = citation.index + citation[0].length;
  }
  body.append(document.createTextNode(text.slice(cursor)));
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
    type.textContent = article.source_url ? "OFFICIAL GOV.PL SOURCE" : "LOCAL FILE";
    const title = document.createElement("span");
    title.className = "source-title";
    title.textContent = article.title || article.section;
    const meta = document.createElement("span");
    meta.className = "source-meta";
    meta.textContent =
      article.section && article.section !== article.title ? article.section : "";
    const matched = document.createElement("span");
    matched.className = "source-match";
    matched.textContent = "MATCHED LOCAL PASSAGE ↗";
    card.append(type, title, meta, matched);
    card.addEventListener("click", () => showArticle(article));
    sourceList.append(card);
  }
  showArticle(matches[0]);
}

function setModelStatus(health) {
  activeModel = health.model || "local model";
  const ready = health.model_available;
  const label = ready
    ? `${activeModel} · LOCAL MODEL`
    : health.llm_connected
      ? "OLLAMA · MODEL MISSING"
      : "OLLAMA · UNAVAILABLE";
  modelBadge.replaceChildren();
  const badgeDot = document.createElement("span");
  modelBadge.append(document.createTextNode(` ${label}`));
  modelBadge.prepend(badgeDot);
  modelCaption.replaceChildren();
  const dot = document.createElement("span");
  dot.className = "tiny-dot";
  modelCaption.append(dot, document.createTextNode(
    ready
      ? ` ${activeModel} · source-grounded`
      : health.error || " Local model unavailable"
  ));
  backendStatus.textContent = ready
    ? `Local model connected · ${activeModel}`
    : health.error || "Ollama model unavailable";
}

function projectPoint([latitude, longitude]) {
  const width = mapBounds.east - mapBounds.west;
  const height = mapBounds.north - mapBounds.south;
  return [
    ((longitude - mapBounds.west) / width) * 640,
    ((mapBounds.north - latitude) / height) * 440,
  ];
}

function renderOsmMap(map) {
  mapBounds = map.bbox;
  const fragment = document.createDocumentFragment();
  for (const road of map.roads) {
    if (road.coordinates.length < 2) continue;
    const path = document.createElementNS(SVG_NS, "path");
    const points = road.coordinates.map(projectPoint);
    path.setAttribute(
      "d",
      points.map(([x, y], index) => `${index ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ")
    );
    const highway = String(road.highway || "road").replaceAll("_", "-");
    path.setAttribute("class", `osm-road osm-road-${highway}`);
    path.setAttribute("vector-effect", "non-scaling-stroke");
    if (road.name?.length) {
      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = road.name[0];
      path.append(title);
    }
    fragment.append(path);
  }
  roadLayer.replaceChildren(fragment);
  document.querySelector("#map-status").textContent = "Offline OpenStreetMap driving network";
  document.querySelector("#map-scale").textContent =
    `${map.roads.length.toLocaleString()} major road segments · all drivable streets used for routing`;
}

function renderRoute(route) {
  if (!mapBounds || !route.coordinates?.length) return;
  const points = route.coordinates.map(projectPoint);
  routeLine.setAttribute(
    "points",
    points.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ")
  );
  const [startX, startY] = points[0];
  const [endX, endY] = points[points.length - 1];
  routeOriginMarker.setAttribute("cx", String(startX));
  routeOriginMarker.setAttribute("cy", String(startY));
  routeDestinationMarker.setAttribute("cx", String(endX));
  routeDestinationMarker.setAttribute("cy", String(endY));
  routeDetails.replaceChildren();
  routeDetails.hidden = false;
  const summary = document.createElement("strong");
  summary.textContent =
    `${route.origin} → ${route.destination} · ${route.distance_km} km · about ${route.estimated_minutes} min`;
  const estimate = document.createElement("p");
  estimate.textContent = route.estimate_note;
  const roads = document.createElement("p");
  roads.textContent = route.steps.map((step) => `${step.road} (${step.distance_km} km)`).join(" → ");
  routeDetails.append(summary, estimate, roads);
  document.querySelector("#map-scale").textContent = "Route shown · estimated, not live traffic";
}

function appendThinkingIndicator() {
  const message = document.createElement("div");
  message.className = "message assistant-message thinking-message";

  const avatar = document.createElement("div");
  avatar.className = "avatar assistant-avatar";
  avatar.textContent = "⌕";

  const content = document.createElement("div");
  const meta = document.createElement("div");
  meta.className = "message-meta";
  meta.textContent = `LOCAL ${activeModel.toUpperCase()} · THINKING`;

  const bubble = document.createElement("div");
  bubble.className = "thinking-bubble";

  const label = document.createElement("span");
  label.className = "thinking-label";
  label.setAttribute("role", "status");
  label.textContent = "Thinking";

  const dots = document.createElement("span");
  dots.className = "thinking-dots";
  dots.setAttribute("aria-hidden", "true");
  for (let index = 0; index < 3; index += 1) {
    dots.append(document.createElement("span"));
  }

  const elapsed = document.createElement("time");
  elapsed.className = "thinking-elapsed";
  elapsed.setAttribute("aria-live", "off");
  elapsed.textContent = "0:00";

  bubble.append(label, dots, elapsed);
  content.append(meta, bubble);
  message.append(avatar, content);
  conversation.append(message);
  conversation.scrollTop = conversation.scrollHeight;

  const startedAt = Date.now();
  const updateElapsed = () => {
    const seconds = Math.floor((Date.now() - startedAt) / 1000);
    elapsed.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  };
  const timer = window.setInterval(updateElapsed, 1000);

  return () => {
    window.clearInterval(timer);
    message.remove();
  };
}

function appendTraceBlock(parent, title, value) {
  const section = document.createElement("details");
  section.className = "process-section";
  const summary = document.createElement("summary");
  summary.textContent = title;
  const pre = document.createElement("pre");
  if (typeof value === "string") {
    pre.textContent = value;
  } else {
    pre.textContent = JSON.stringify(value, null, 2);
  }
  section.append(summary, pre);
  parent.append(section);
}

function formatToolResult(result) {
  if (typeof result !== "string") return JSON.stringify(result, null, 2);
  try {
    return JSON.stringify(JSON.parse(result), null, 2);
  } catch {
    return result;
  }
}

function appendProcessPanel(parent, process) {
  if (!process || !Array.isArray(process.events)) return;
  const panel = document.createElement("details");
  panel.className = "process-panel";
  const summary = document.createElement("summary");
  summary.textContent = "Show model process";
  panel.append(summary);

  const note = document.createElement("p");
  note.className = "process-note";
  note.textContent =
    "This shows the data and tools sent to the model, not its hidden reasoning.";
  panel.append(note);
  appendTraceBlock(panel, "Your question", process.question || "");

  const requests = process.events.filter((event) => event.type === "model_request");
  const firstRequest = requests[0];
  const systemMessage = firstRequest?.messages?.find(
    (message) => message.role === "system",
  );
  if (systemMessage) {
    appendTraceBlock(panel, "System instructions and context", systemMessage.content);
  }
  if (firstRequest?.tools) {
    appendTraceBlock(panel, "Tools available to the model", firstRequest.tools);
  }

  const searchEvents = process.events.filter(
    (event) => event.type === "tool" && event.name === "search_knowledge",
  );
  const passages = [];
  for (const event of searchEvents) {
    if (event.status !== "completed" || typeof event.result !== "string") continue;
    try {
      const results = JSON.parse(event.result).results;
      if (Array.isArray(results)) passages.push(...results);
    } catch {
      // Invalid search output is still visible in the tool event below.
    }
  }
  const ragSection = document.createElement("details");
  ragSection.className = "process-section";
  const ragSummary = document.createElement("summary");
  ragSummary.textContent = `Retrieved RAG passages (${passages.length})`;
  ragSection.append(ragSummary);
  if (!passages.length) {
    const empty = document.createElement("p");
    empty.textContent = "The search did not return any passages.";
    ragSection.append(empty);
  }
  passages.forEach((passage) => {
    const article = document.createElement("article");
    article.className = "process-passage";
    const heading = document.createElement("strong");
    heading.textContent = [
      passage.citation,
      passage.title || passage.section || "Źródło lokalne",
    ].filter(Boolean).join(" · ");
    const source = document.createElement("small");
    source.textContent =
      passage.section && passage.section !== passage.title ? passage.section : "";
    const text = document.createElement("p");
    text.textContent = passage.text || "";
    article.append(heading, source, text);
    ragSection.append(article);
  });
  panel.append(ragSection);

  const timeline = document.createElement("div");
  timeline.className = "process-timeline";
  process.events.forEach((event, index) => {
    const item = document.createElement("details");
    item.className = "process-section";
    if (event.type === "model_request") {
      item.classList.add("process-request");
      const summaryText = `Model request · round ${requests.indexOf(event) + 1}`;
      const payload = {
        model: process.model,
        messages: event.messages,
        tools: event.tools,
        stream: process.stream,
      };
      const summaryItem = document.createElement("summary");
      summaryItem.textContent = summaryText;
      const pre = document.createElement("pre");
      pre.textContent = JSON.stringify(payload, null, 2);
      item.append(summaryItem, pre);
    } else if (event.type === "tool") {
      const summaryItem = document.createElement("summary");
      summaryItem.textContent =
        `Tool: ${event.name} · ${event.status || "unknown"}`;
      item.append(summaryItem);
      appendTraceBlock(item, "Arguments", event.arguments || {});
      if (event.result !== null && event.result !== undefined) {
        appendTraceBlock(item, "Result", formatToolResult(event.result));
      }
    } else {
      return;
    }
    item.dataset.step = String(index + 1);
    timeline.append(item);
  });
  if (timeline.childElementCount) {
    const timelineSection = document.createElement("details");
    timelineSection.className = "process-section";
    const timelineSummary = document.createElement("summary");
    timelineSummary.textContent = "Process timeline";
    timelineSection.append(timelineSummary, timeline);
    panel.append(timelineSection);
  }
  parent.append(panel);
}

function appendMessage(role, text, matches = [], mode = "answer", process = null) {
  const message = document.createElement("div");
  message.className = `message ${role === "user" ? "user-message" : "assistant-message"}`;
  const avatar = document.createElement("div");
  avatar.className = `avatar ${role === "user" ? "user-avatar" : "assistant-avatar"}`;
  avatar.textContent = role === "user" ? "OP" : "⌕";

  const content = document.createElement("div");
  const meta = document.createElement("div");
  meta.className = "message-meta";
  meta.textContent = role === "user"
    ? "YOU · NOW"
    : mode === "error"
      ? "LOCAL MODEL · ERROR"
      : matches.length
        ? `LOCAL ${activeModel.toUpperCase()} · LOCAL SOURCES`
        : `LOCAL ${activeModel.toUpperCase()} · NO MATCHING FILES`;
  content.append(meta);

  const body = document.createElement(role === "user" ? "div" : "p");
  if (role === "user") body.className = "message-bubble";
  if (role === "user") {
    body.textContent = text;
  } else {
    appendAnswerWithCitations(body, text, matches);
  }
  content.append(body);

  if (role === "assistant" && matches.length) {
    const citations = document.createElement("div");
    citations.className = "citation-row";
    matches.forEach((article, index) => {
      const citation = document.createElement("a");
      citation.className = "citation";
      citation.href = articleSourceHref(article);
      citation.target = "_blank";
      citation.rel = "noopener noreferrer";
      citation.textContent = `${article.citation || `[S${index + 1}]`} ${article.title || article.section} ↗`;
      citations.append(citation);
    });
    content.append(citations);
  }
  if (role === "assistant") {
    const note = document.createElement("div");
    note.className = "answer-note";
    note.textContent = mode === "error"
      ? "ⓘ Check that Ollama is running and both the chat and embedding models are downloaded."
      : matches.length
        ? "ⓘ Generated by the local model from retrieved passages; citations link to verified gov.pl sources when available."
        : "ⓘ No matching local files. This general-knowledge answer is not verified against local sources.";
    content.append(note);
    appendProcessPanel(content, process);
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

input.addEventListener("keydown", (event) => {
  if (
    event.key === "Enter" &&
    !event.shiftKey &&
    !event.isComposing &&
    event.keyCode !== 229
  ) {
    event.preventDefault();
    form.requestSubmit();
  }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const sendButton = form.querySelector(".send-button");
  if (sendButton.disabled) return;
  const text = input.value.trim();
  if (!text) return;
  appendMessage("user", text);
  input.value = "";
  sendButton.disabled = true;
  const removeThinkingIndicator = appendThinkingIndicator();
  try {
    const response = await requestJson("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });
    if (response.mode === "local-llm") {
      setModelStatus({
        llm_connected: true,
        model_available: true,
        model: activeModel,
      });
    }
    if (response.routes?.length) renderRoute(response.routes[response.routes.length - 1]);
    renderArticles(response.articles);
    removeThinkingIndicator();
    appendMessage("assistant", response.answer, response.articles, "answer", response.process);
  } catch (error) {
    removeThinkingIndicator();
    appendMessage(
      "assistant",
      `Local backend error: ${error.message}`,
      error.payload?.articles || [],
      "error",
      error.payload?.process,
    );
  } finally {
    removeThinkingIndicator();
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
  heading.textContent = "Ask the local assistant";
  const description = document.createElement("p");
  description.textContent = "Your question is answered from matching passages in files stored on this device.";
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

document.querySelectorAll(".map-zoom-controls button").forEach((button) => {
  button.addEventListener("click", () => {
    const map = document.querySelector(".map-art");
    const current = Number(map.dataset.zoom || "1");
    const next = button.textContent === "+" ? Math.min(current + 0.1, 1.5) : Math.max(current - 0.1, 0.8);
    map.dataset.zoom = String(next);
    map.style.transform = `scale(${next})`;
  });
});

document.querySelector("#route-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const origin = document.querySelector("#route-origin").value.trim();
  const destination = document.querySelector("#route-destination").value.trim();
  const avoidRoads = document.querySelector("#route-avoid-roads").value
    .split(",")
    .map((road) => road.trim())
    .filter(Boolean);
  const button = event.currentTarget.querySelector("button[type='submit']");
  button.disabled = true;
  routeDetails.hidden = false;
  routeDetails.textContent = "Calculating offline route…";
  try {
    const response = await requestJson("/api/route", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ origin, destination, avoid_roads: avoidRoads }),
    });
    renderRoute(response.route);
  } catch (error) {
    routeDetails.textContent = `Route unavailable: ${error.message}`;
  } finally {
    button.disabled = false;
  }
});

requestJson("/api/health")
  .then((health) => {
    setModelStatus(health);
  })
  .catch(() => {
    setModelStatus({
      llm_connected: false,
      model_available: false,
      error: "Local backend unavailable",
    });
    backendStatus.textContent = "Local backend unavailable";
  });

requestJson("/api/map")
  .then(renderOsmMap)
  .catch((error) => {
    document.querySelector("#map-status").textContent = "Warsaw OSM map unavailable";
    document.querySelector("#map-scale").textContent = error.message;
  });
