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
const mapLayers = document.querySelector("#map-layers");
const roadCanvas = document.querySelector("#osm-road-canvas");
const routeLine = document.querySelector("#route-line");
const routeOriginMarker = document.querySelector("#route-origin-marker");
const routeDestinationMarker = document.querySelector("#route-destination-marker");
const routeDetails = document.querySelector("#route-details");
let articles = [];
let searchTimer;
let activeModel = "qwen3:1.7b";
let mapBounds;
let osmRoads = [];
const ROAD_DRAW_STYLES = {
  motorway: { color: "#e89a70", width: 2.2 },
  "motorway-link": { color: "#e89a70", width: 2.2 },
  trunk: { color: "#e8b77c", width: 1.8 },
  "trunk-link": { color: "#e8b77c", width: 1.8 },
  primary: { color: "#f0d091", width: 1.6 },
  "primary-link": { color: "#f0d091", width: 1.6 },
  secondary: { color: "#fff", width: 1.4 },
  "secondary-link": { color: "#fff", width: 1.4 },
  tertiary: { color: "#fff", width: 1.2 },
  "tertiary-link": { color: "#fff", width: 1.2 },
};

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

function setModelStatus(connected, model = "Qwen2.5") {
  activeModel = model;
  modelBadge.replaceChildren();
  const badgeDot = document.createElement("span");
  modelBadge.append(document.createTextNode(
    connected ? ` ${model} · LOCAL MODEL` : " LOCAL SEARCH · NO LLM"
  ));
  modelBadge.prepend(badgeDot);
  modelCaption.replaceChildren();
  const dot = document.createElement("span");
  dot.className = "tiny-dot";
  modelCaption.append(dot, document.createTextNode(
    connected ? ` ${model} · source-grounded` : " Local search · model unavailable"
  ));
  backendStatus.textContent = connected
    ? `Local model connected · ${model}`
    : "Local search connected · Ollama model unavailable";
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
  osmRoads = map.roads;
  drawRoadNetwork();
  document.querySelector("#map-status").textContent = "Offline OpenStreetMap driving network";
  document.querySelector("#map-scale").textContent =
    `${map.roads.length.toLocaleString()} major road segments · all drivable streets used for routing`;
}

function drawRoadNetwork() {
  if (!mapBounds) return;
  const bounds = roadCanvas.getBoundingClientRect();
  if (!bounds.width || !bounds.height) return;
  const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
  roadCanvas.width = Math.round(bounds.width * pixelRatio);
  roadCanvas.height = Math.round(bounds.height * pixelRatio);
  const context = roadCanvas.getContext("2d");
  if (!context) {
    document.querySelector("#map-status").textContent = "Canvas rendering unavailable";
    return;
  }
  context.setTransform(
    roadCanvas.width / 640,
    0,
    0,
    roadCanvas.height / 440,
    0,
    0
  );
  context.clearRect(0, 0, 640, 440);

  const groups = new Map();
  for (const road of osmRoads) {
    if (road.coordinates.length < 2) continue;
    const highway = String(road.highway || "road").replaceAll("_", "-");
    const style = ROAD_DRAW_STYLES[highway] || { color: "#fff", width: 1 };
    const key = `${style.color}:${style.width}`;
    if (!groups.has(key)) groups.set(key, { style, lines: [] });
    groups.get(key).lines.push(road.coordinates);
  }

  context.lineCap = "round";
  context.lineJoin = "round";
  for (const { style, lines } of groups.values()) {
    context.beginPath();
    for (const coordinates of lines) {
      const [firstX, firstY] = projectPoint(coordinates[0]);
      context.moveTo(firstX, firstY);
      for (let index = 1; index < coordinates.length; index += 1) {
        const [x, y] = projectPoint(coordinates[index]);
        context.lineTo(x, y);
      }
    }
    context.strokeStyle = style.color;
    context.lineWidth = style.width;
    context.stroke();
  }
}

new ResizeObserver(drawRoadNetwork).observe(document.querySelector(".map-canvas"));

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

function appendMessage(role, text, matches = [], mode = "local-search") {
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
    : mode === "local-llm"
      ? `LOCAL ${activeModel.toUpperCase()} · SOURCE-GROUNDED`
      : mode === "local-tools"
        ? "LOCAL OFFLINE MAP"
        : "LOCAL SEARCH · NO LLM";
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
    note.textContent =
      mode === "local-llm"
        ? "ⓘ Generated locally from matched local passages."
        : mode === "local-tools"
          ? "ⓘ Calculated locally with offline map data."
          : "ⓘ Search excerpts only; the local model is not connected.";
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
    if (response.mode === "local-llm") {
      setModelStatus(true);
    } else if (response.mode === "local-search") {
      setModelStatus(false);
    }
    if (response.routes?.length) renderRoute(response.routes[response.routes.length - 1]);
    renderArticles(response.articles);
    appendMessage(
      "assistant",
      response.answer,
      response.articles,
      response.mode
    );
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
    const current = Number(mapLayers.dataset.zoom || "1");
    const next = button.textContent === "+" ? Math.min(current + 0.1, 1.5) : Math.max(current - 0.1, 0.8);
    mapLayers.dataset.zoom = String(next);
    mapLayers.style.transform = `scale(${next})`;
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
    setModelStatus(health.llm_connected, health.model || "Qwen2.5");
  })
  .catch(() => {
    setModelStatus(false);
    backendStatus.textContent = "Local backend unavailable";
  });

requestJson("/api/map")
  .then(renderOsmMap)
  .catch((error) => {
    document.querySelector("#map-status").textContent = "Warsaw OSM map unavailable";
    document.querySelector("#map-scale").textContent = error.message;
  });
