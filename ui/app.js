const conversation = document.querySelector("#conversation");
const input = document.querySelector("#chat-input");
const form = document.querySelector("#chat-form");
const sourceList = document.querySelector("#source-list");
const filter = document.querySelector("#article-filter");
const articleTitle = document.querySelector("#article-title");
const articleExcerpt = document.querySelector("#article-excerpt");
const articleSource = document.querySelector("#article-source");
const articleOpen = document.querySelector("#article-open");
const sourceCount = document.querySelector("#source-count");
const backendStatus = document.querySelector("#backend-status");
const modelBadge = document.querySelector("#model-badge");
const modelCaption = document.querySelector("#model-caption");
const mapElement = document.querySelector("#osm-map");
const mapPanel = document.querySelector(".map-panel");
const mapExpand = document.querySelector(".map-expand");
const mapScale = document.querySelector("#map-scale");
const routeDetails = document.querySelector("#route-details");
let articles = [];
let searchTimer;
let activeModel = "qwen3:1.7b";
let osmMap;
let routeSource;
let routeLayersReady = false;
let pendingRoute;
const DEFAULT_MAP_CENTER = [52.2297, 21.0122];
const DEFAULT_MAP_ZOOM = 12;
let mapTilesLoaded = false;
let routingMapFallback = false;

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
  const sourcePath = article.id.split("/").map(encodeURIComponent).join("/");
  return `/api/source/${sourcePath}`;
}

function sourceTypeLabel(article) {
  if (!article.source_url) return "LOCAL FILE";
  try {
    const hostname = new URL(article.source_url).hostname.toLowerCase();
    return hostname === "gov.pl" || hostname.endsWith(".gov.pl")
      ? "OFFICIAL GOV.PL SOURCE"
      : "LINKED WEB SOURCE";
  } catch {
    return "LINKED SOURCE";
  }
}

function showArticle(article) {
  articleTitle.textContent = article.section || article.title;
  articleExcerpt.textContent = article.text;
  articleSource.textContent = article.source_url || article.source;
  articleSource.href = articleSourceHref(article);
  articleSource.title = article.source_url
    ? "Open the linked source"
    : "Open the local source file";
  articleOpen.disabled = !article.id;
  articleOpen.onclick = () => {
    if (!article.id) return;
    window.open(articleSourceHref(article), "_blank", "noopener");
  };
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
    type.textContent = sourceTypeLabel(article);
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

function setModelStatus(health) {
  activeModel = health.model || "qwen3:1.7b";
  const connected = Boolean(health.llm_connected ?? health.connected);
  const chatAvailable = Boolean(health.chat_model_available);
  const embeddingAvailable = Boolean(health.embedding_model_available);
  const available = Boolean(health.model_available);
  const state = available ? "ready" : connected ? "missing" : "offline";
  const label = available
    ? `${activeModel} · LOCAL MODEL`
    : !connected
      ? "OLLAMA · UNAVAILABLE"
      : !chatAvailable && !embeddingAvailable
        ? "CHAT + EMBEDDING MODELS MISSING"
        : !chatAvailable
          ? "CHAT MODEL MISSING"
          : "EMBEDDING MODEL MISSING";
  const details = available
    ? `${activeModel} · source-grounded`
    : health.error || (connected ? label : "Ollama is not reachable");
  modelBadge.replaceChildren();
  modelBadge.dataset.state = state;
  const badgeDot = document.createElement("span");
  modelBadge.append(document.createTextNode(` ${label}`));
  modelBadge.prepend(badgeDot);
  modelCaption.replaceChildren();
  modelCaption.dataset.state = state;
  const dot = document.createElement("span");
  dot.className = "tiny-dot";
  modelCaption.append(dot, document.createTextNode(` ${details}`));
  backendStatus.textContent = available
    ? `Local model connected · ${activeModel}`
    : health.error || label;
}

function initializeOsmMap() {
  const mapStatus = document.querySelector("#map-status");
  mapStatus.textContent = "Loading local offline map…";
  osmMap = new maplibregl.Map({
    container: mapElement,
    style: new URL("/map-style.json", window.location.href).href,
    center: [DEFAULT_MAP_CENTER[1], DEFAULT_MAP_CENTER[0]],
    zoom: DEFAULT_MAP_ZOOM,
    minZoom: 8,
    maxZoom: 16,
    attributionControl: false,
    maxPitch: 0,
  });
  osmMap.on("load", () => {
    routingMapFallback =
      osmMap.getStyle().name === "Trinitite offline routing map";
    if (routingMapFallback) {
      mapStatus.textContent = "Loading reduced offline road map…";
    }
    addRouteLayers();
    updateMapScale();
    if (pendingRoute) renderRoute(pendingRoute);
  });
  osmMap.on("idle", () => {
    if (mapTilesLoaded || osmMap.queryRenderedFeatures().length === 0) return;
    mapTilesLoaded = true;
    mapStatus.textContent = routingMapFallback
      ? "Limited offline OSM road map · routing data"
      : "OpenFreeMap Liberty · local offline vector map";
  });
  osmMap.on("error", ({ error }) => {
    if (mapTilesLoaded) return;
    mapStatus.textContent = routingMapFallback
      ? `Offline routing map unavailable: ${error?.message || "Road data request failed."}`
      : `Offline map unavailable: ${error?.message || "Local tile request failed."}`;
  });
  osmMap.on("zoomend", updateMapScale);
}

function updateMapScale() {
  const zoom = osmMap ? osmMap.getZoom().toFixed(1) : "—";
  const mapName = routingMapFallback ? "Offline OSM road graph" : "Offline OpenFreeMap";
  mapScale.textContent = `${mapName} · zoom ${zoom}`;
}

function addRouteLayers() {
  if (!osmMap || !osmMap.isStyleLoaded() || osmMap.getSource("planned-route")) return;
  const emptyFeatureCollection = { type: "FeatureCollection", features: [] };
  osmMap.addSource("planned-route", {
    type: "geojson",
    data: emptyFeatureCollection,
  });
  routeSource = osmMap.getSource("planned-route");
  const firstSymbolLayer = osmMap.getStyle().layers.find((layer) => layer.type === "symbol")?.id;
  osmMap.addLayer({
    id: "planned-route-casing",
    type: "line",
    source: "planned-route",
    layout: {
      "line-cap": "round",
      "line-join": "round",
    },
    paint: {
      "line-color": "#fff",
      "line-width": 9,
      "line-opacity": 0.95,
    },
  }, firstSymbolLayer);
  osmMap.addLayer({
    id: "planned-route-line",
    type: "line",
    source: "planned-route",
    layout: {
      "line-cap": "round",
      "line-join": "round",
    },
    paint: {
      "line-color": "#307ac2",
      "line-width": 5,
      "line-opacity": 1,
    },
  }, firstSymbolLayer);
  osmMap.addLayer({
    id: "planned-route-endpoints",
    type: "circle",
    source: "planned-route",
    filter: ["==", ["geometry-type"], "Point"],
    paint: {
      "circle-radius": 7,
      "circle-color": ["match", ["get", "kind"], "start", "#278456", "#d75243"],
      "circle-stroke-color": "#fff",
      "circle-stroke-width": 2,
    },
  }, firstSymbolLayer);
  routeLayersReady = true;
}

document.querySelectorAll(".map-zoom-controls button").forEach((button) => {
  button.addEventListener("click", () => {
    if (!osmMap) return;
    if (button.dataset.mapAction === "reset") {
      osmMap.jumpTo({
        center: [DEFAULT_MAP_CENTER[1], DEFAULT_MAP_CENTER[0]],
        zoom: DEFAULT_MAP_ZOOM,
        bearing: 0,
        pitch: 0,
      });
    } else if (button.dataset.mapAction === "zoom-in") {
      osmMap.zoomIn();
    } else {
      osmMap.zoomOut();
    }
  });
});

function updateMapFullscreenState() {
  const isFullscreen =
    document.fullscreenElement === mapPanel ||
    mapPanel.classList.contains("map-fullscreen");
  mapExpand.setAttribute("aria-label", isFullscreen ? "Exit full screen" : "Expand map");
  mapExpand.title = isFullscreen ? "Exit full screen" : "Expand map";
  mapExpand.setAttribute("aria-pressed", String(isFullscreen));
  window.requestAnimationFrame(() => osmMap?.resize());
}

mapExpand.addEventListener("click", async () => {
  try {
    if (document.fullscreenElement === mapPanel) {
      await document.exitFullscreen();
    } else if (mapPanel.classList.contains("map-fullscreen")) {
      mapPanel.classList.remove("map-fullscreen");
      updateMapFullscreenState();
    } else if (document.fullscreenEnabled && mapPanel.requestFullscreen) {
      await mapPanel.requestFullscreen();
    } else {
      mapPanel.classList.add("map-fullscreen");
      updateMapFullscreenState();
    }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    document.querySelector("#map-status").textContent =
      `Full-screen mode unavailable: ${message}`;
  }
});

document.addEventListener("fullscreenchange", updateMapFullscreenState);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && mapPanel.classList.contains("map-fullscreen")) {
    mapPanel.classList.remove("map-fullscreen");
    updateMapFullscreenState();
  }
});

function renderRoute(route) {
  if (!osmMap || !routeLayersReady) {
    pendingRoute = route;
    renderRouteDetails(route);
    return;
  }
  pendingRoute = null;
  const coordinates = (route.coordinates || []).map(([latitude, longitude]) => [
    longitude,
    latitude,
  ]);
  const features = [];
  if (coordinates.length >= 2) {
    features.push({
      type: "Feature",
      properties: {},
      geometry: { type: "LineString", coordinates },
    });
    features.push(
      {
        type: "Feature",
        properties: { kind: "start" },
        geometry: { type: "Point", coordinates: coordinates[0] },
      },
      {
        type: "Feature",
        properties: { kind: "end" },
        geometry: { type: "Point", coordinates: coordinates.at(-1) },
      },
    );
    routeSource.setData({ type: "FeatureCollection", features });
    const bounds = coordinates.reduce(
      (result, coordinate) => result.extend(coordinate),
      new maplibregl.LngLatBounds(coordinates[0], coordinates[0]),
    );
    osmMap.fitBounds(bounds, { padding: 48, maxZoom: 16 });
  } else {
    routeSource.setData({ type: "FeatureCollection", features });
  }
  renderRouteDetails(route);
}

function renderRouteDetails(route) {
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
  const timer = window.setInterval(() => {
    const seconds = Math.floor((Date.now() - startedAt) / 1000);
    elapsed.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  }, 1000);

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
  pre.textContent = typeof value === "string"
    ? value
    : JSON.stringify(value, null, 2);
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
      // Invalid search output remains visible in the tool event below.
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
      passage.section || passage.source || "Local source",
    ].filter(Boolean).join(" · ");
    const source = document.createElement("small");
    source.textContent = passage.source || "";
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
      const summaryItem = document.createElement("summary");
      summaryItem.textContent = `Model request · round ${requests.indexOf(event) + 1}`;
      const pre = document.createElement("pre");
      pre.textContent = JSON.stringify(
        {
          model: process.model,
          messages: event.messages,
          tools: event.tools,
          stream: process.stream,
        },
        null,
        2,
      );
      item.append(summaryItem, pre);
    } else if (event.type === "tool") {
      const summaryItem = document.createElement("summary");
      summaryItem.textContent = `Tool: ${event.name} · ${event.status || "unknown"}`;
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

function appendInlineMarkdown(container, text) {
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|\[[^\]]+\]\([^)]+\)|~~[^~]+~~|\*[^*]+\*|_[^_]+_)/g;
  let position = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > position) {
      container.append(document.createTextNode(text.slice(position, match.index)));
    }
    const token = match[0];
    if (token.startsWith("`") && token.endsWith("`")) {
      const code = document.createElement("code");
      code.textContent = token.slice(1, -1);
      container.append(code);
    } else if (token.startsWith("**") || token.startsWith("__")) {
      const strong = document.createElement("strong");
      appendInlineMarkdown(strong, token.slice(2, -2));
      container.append(strong);
    } else if (token.startsWith("~~")) {
      const del = document.createElement("del");
      appendInlineMarkdown(del, token.slice(2, -2));
      container.append(del);
    } else if (token.startsWith("[")) {
      const linkMatch = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      const href = linkMatch?.[2].trim();
      if (linkMatch && /^(https?:\/\/|mailto:)/i.test(href)) {
        const link = document.createElement("a");
        link.textContent = linkMatch[1];
        link.href = href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        container.append(link);
      } else {
        container.append(document.createTextNode(token));
      }
    } else {
      const emphasis = document.createElement("em");
      appendInlineMarkdown(emphasis, token.slice(1, -1));
      container.append(emphasis);
    }
    position = match.index + token.length;
  }
  if (position < text.length) {
    container.append(document.createTextNode(text.slice(position)));
  }
}

function appendAnswerMarkdown(body, text, matches) {
  const articlesByCitation = new Map(
    matches.map((article, index) => [article.citation || `[S${index + 1}]`, article]),
  );
  const normalized = String(text ?? "").replace(/\r\n?/g, "\n");
  const lines = normalized.split("\n");
  const appendInline = (container, value) => {
    const marker = /\[S\d+\]/g;
    let cursor = 0;
    for (const citation of value.matchAll(marker)) {
      appendInlineMarkdown(container, value.slice(cursor, citation.index));
      const article = articlesByCitation.get(citation[0]);
      if (!article?.id) {
        container.append(document.createTextNode(citation[0]));
      } else {
        const link = document.createElement("a");
        link.className = "answer-inline-citation";
        link.href = articleSourceHref(article);
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = citation[0];
        link.setAttribute("aria-label", `Open source ${citation[0]}`);
        container.append(link);
      }
      cursor = citation.index + citation[0].length;
    }
    appendInlineMarkdown(container, value.slice(cursor));
  };
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) { index += 1; continue; }
    const fence = line.match(/^```(?:([\w-]+))?\s*$/);
    if (fence) {
      const codeLines = [];
      index += 1;
      while (index < lines.length && !/^```\s*$/.test(lines[index])) codeLines.push(lines[index++]);
      if (index < lines.length) index += 1;
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      if (fence[1]) code.dataset.language = fence[1];
      code.textContent = codeLines.join("\n");
      pre.append(code); body.append(pre); continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      const element = document.createElement(`h${heading[1].length}`);
      appendInline(element, heading[2]); body.append(element); index += 1; continue;
    }
    if (/^([-*_])(?:\s*\1){2,}\s*$/.test(line)) { body.append(document.createElement("hr")); index += 1; continue; }
    const unordered = line.match(/^\s*[-+*]\s+(.+)$/);
    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (unordered || ordered) {
      const list = document.createElement(unordered ? "ul" : "ol");
      const itemPattern = unordered ? /^\s*[-+*]\s+(.+)$/ : /^\s*\d+[.)]\s+(.+)$/;
      while (index < lines.length) {
        const item = lines[index].match(itemPattern);
        if (!item) break;
        const li = document.createElement("li"); appendInline(li, item[1]); list.append(li); index += 1;
      }
      body.append(list); continue;
    }
    if (/^>\s?/.test(line)) {
      const quote = document.createElement("blockquote");
      while (index < lines.length && /^>\s?/.test(lines[index])) {
        if (quote.childNodes.length) quote.append(document.createElement("br"));
        appendInline(quote, lines[index++].replace(/^>\s?/, ""));
      }
      body.append(quote); continue;
    }
    const paragraphLines = [];
    while (index < lines.length && lines[index].trim() && !/^(#{1,6})\s|^```|^\s*[-+*]\s+|^\s*\d+[.)]\s+|^>\s?|^([-*_])(?:\s*\1){2,}\s*$/.test(lines[index])) paragraphLines.push(lines[index++]);
    if (paragraphLines.length) {
      const paragraph = document.createElement("p");
      paragraphLines.forEach((value, lineIndex) => { if (lineIndex) paragraph.append(document.createElement("br")); appendInline(paragraph, value); });
      body.append(paragraph);
    }
  }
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
    appendInlineMarkdown(body, text.slice(cursor, citation.index));
    const article = articlesByCitation.get(citation[0]);
    if (!article?.id) {
      body.append(document.createTextNode(citation[0]));
    } else {
      const link = document.createElement("a");
      link.className = "answer-inline-citation";
      link.href = articleSourceHref(article);
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = citation[0];
      link.setAttribute("aria-label", `Open source ${citation[0]}`);
      body.append(link);
    }
    cursor = citation.index + citation[0].length;
  }
  appendInlineMarkdown(body, text.slice(cursor));
}

function appendMessage(role, text, matches = [], mode = "local-search", process = null) {
  conversation.querySelector(".empty-conversation")?.remove();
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
  if (role === "user") {
    body.className = "message-bubble";
    body.textContent = text;
  } else {
    body.className = "answer-content";
    appendAnswerMarkdown(body, text, matches);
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
      citation.textContent =
        `${article.citation || `[S${index + 1}]`} ${article.section || article.title} ↗`;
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
        chat_model_available: true,
        embedding_model_available: true,
        model: activeModel,
      });
    }
    if (response.routes?.length) renderRoute(response.routes[response.routes.length - 1]);
    renderArticles(response.articles);
    removeThinkingIndicator();
    appendMessage(
      "assistant",
      response.answer,
      response.articles,
      response.mode,
      response.process,
    );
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
      model: activeModel,
      error: "Local backend unavailable",
    });
  });

initializeOsmMap();
