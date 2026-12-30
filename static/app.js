(() => {
  const $ = id => document.getElementById(id);

  // ---------- Preferences (non-sensitive UI settings only) ----------
  const PREFS_KEY = "aura_ui_prefs_v1";
  const loadPrefs = () => {
    try {
      return JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
    } catch {
      return {};
    }
  };
  const savePrefs = () => {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
    } catch {
      // Ignore storage quota / privacy mode errors
    }
  };

  const systemReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const prefs = Object.assign({
    theme: "dark",
    voiceConsent: false,
    autoTts: false,
    reducedMotion: systemReducedMotion
  }, loadPrefs());

  // ---------- State (Conversations kept strictly in-memory) ----------
  const sessions = [];
  let activeSessionId = null;
  let isBusy = false;
  let orbState = "idle"; // idle | listening | thinking | responding | error
  let audioLevel = 0;
  let userScrolledUp = false;
  let recognition = null;
  let isListening = false;
  let activeUtterance = null;

  function createSession() {
    const id = "s-" + Date.now() + "-" + Math.random().toString(36).slice(2, 6);
    const session = {
      id,
      title: "New conversation",
      turns: [],      // [{question, answer}] sent as history (max 4)
      messages: [],   // [{role, text, pages, sensitive, error}]
      sensitive: false
    };
    sessions.unshift(session);
    activeSessionId = id;
    return session;
  }

  function getActiveSession() {
    return sessions.find(s => s.id === activeSessionId) || null;
  }

  // ---------- Theme & Greeting ----------
  function applyTheme(theme) {
    prefs.theme = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", prefs.theme);
    $("theme-label").textContent = prefs.theme === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode";
    savePrefs();
  }

  function applyReducedMotion(enabled) {
    prefs.reducedMotion = Boolean(enabled);
    document.documentElement.classList.toggle("reduced-motion", prefs.reducedMotion);
    $("setting-reduced-motion").checked = prefs.reducedMotion;
    savePrefs();
  }

  function updateGreeting() {
    const hour = new Date().getHours();
    let text = "Good evening.";
    if (hour < 12) text = "Good morning.";
    else if (hour < 17) text = "Good afternoon.";
    $("greeting-heading").textContent = text;
  }

  // ---------- Interactive AI Orb (2D Canvas, GPU-light) ----------
  class AuraOrb {
    constructor(canvas, particleCount) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.particles = Array.from({ length: particleCount }, (_, i) => ({
        angle: (i / particleCount) * Math.PI * 2,
        radiusFactor: 0.56 + (i % 5) * 0.075,
        speed: (0.25 + (i % 4) * 0.12) * (i % 2 === 0 ? 1 : -1),
        size: 1.2 + (i % 3) * 0.75
      }));
      this.phase = 0;
      this.ringAngle = 0;
    }

    resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const rect = this.canvas.getBoundingClientRect();
      const size = Math.min(rect.width, rect.height);
      if (!size) return false;
      const pixels = Math.round(size * dpr);
      if (this.canvas.width !== pixels || this.canvas.height !== pixels) {
        this.canvas.width = pixels;
        this.canvas.height = pixels;
      }
      this.dpr = pixels / size;
      this.size = size;
      return true;
    }

    draw(dt) {
      if (!this.resize()) return;
      const ctx = this.ctx;
      const w = this.size;
      const cx = w / 2;
      const cy = w / 2;
      const baseR = w * 0.28;

      ctx.save();
      ctx.scale(this.dpr, this.dpr);
      ctx.clearRect(0, 0, w, w);

      const speedMult = orbState === "thinking" ? 2.6 : orbState === "listening" ? 1.7 : orbState === "responding" ? 1.4 : 0.75;
      if (!prefs.reducedMotion) {
        this.phase += dt * speedMult;
        this.ringAngle += dt * (orbState === "thinking" ? 1.9 : 0.5);
      }

      // Color palette by state
      let primary = "34, 211, 238";   // cyan
      let secondary = "59, 130, 246"; // blue
      let tertiary = "139, 92, 246";  // violet
      if (orbState === "error") {
        primary = "245, 158, 11";     // amber
        secondary = "217, 119, 6";
        tertiary = "245, 158, 11";
      }

      const breath = prefs.reducedMotion ? 0 : Math.sin(this.phase * 1.4) * 0.06;
      const listenBoost = orbState === "listening" ? Math.max(audioLevel, 0.2 + 0.15 * Math.sin(this.phase * 4)) * 0.18 : 0;
      const respondBoost = orbState === "responding" && !prefs.reducedMotion ? Math.abs(Math.sin(this.phase * 2.5)) * 0.1 : 0;
      const coreR = baseR * (1 + breath + listenBoost + respondBoost);

      // Ambient outer glow
      const outerGlow = ctx.createRadialGradient(cx, cy, coreR * 0.2, cx, cy, coreR * 1.9);
      outerGlow.addColorStop(0, `rgba(${primary}, 0.34)`);
      outerGlow.addColorStop(0.5, `rgba(${secondary}, 0.14)`);
      outerGlow.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = outerGlow;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR * 1.9, 0, Math.PI * 2);
      ctx.fill();

      // Core sphere
      const coreGrad = ctx.createRadialGradient(cx - coreR * 0.25, cy - coreR * 0.25, coreR * 0.1, cx, cy, coreR);
      coreGrad.addColorStop(0, `rgba(255, 255, 255, 0.85)`);
      coreGrad.addColorStop(0.35, `rgba(${primary}, 0.82)`);
      coreGrad.addColorStop(0.75, `rgba(${secondary}, 0.6)`);
      coreGrad.addColorStop(1, `rgba(${tertiary}, 0.22)`);
      ctx.fillStyle = coreGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
      ctx.fill();

      // Energy rings (prominent in thinking & listening)
      if (w >= 80) {
        const ringCount = orbState === "thinking" ? 2 : 1;
        for (let r = 0; r < ringCount; r++) {
          ctx.save();
          ctx.translate(cx, cy);
          ctx.rotate(this.ringAngle * (r === 0 ? 1 : -1.3));
          ctx.strokeStyle = r === 0 ? `rgba(${primary}, 0.45)` : `rgba(${tertiary}, 0.4)`;
          ctx.lineWidth = orbState === "thinking" ? 1.8 : 1.1;
          ctx.beginPath();
          const rx = coreR * (1.28 + r * 0.2);
          const ry = coreR * (1.12 + r * 0.16);
          ctx.ellipse(0, 0, rx, ry, r * 0.6, 0, Math.PI * 1.55);
          ctx.stroke();
          ctx.restore();
        }
      }

      // Listening audio-wave ring
      if (orbState === "listening" && w >= 80 && !prefs.reducedMotion) {
        ctx.strokeStyle = `rgba(${primary}, 0.65)`;
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        const steps = 48;
        for (let i = 0; i <= steps; i++) {
          const a = (i / steps) * Math.PI * 2;
          const wave = Math.sin(a * 6 + this.phase * 5) * (4 + audioLevel * 12);
          const rad = coreR * 1.38 + wave;
          const px = cx + Math.cos(a) * rad;
          const py = cy + Math.sin(a) * rad;
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.closePath();
        ctx.stroke();
      }

      // Orbiting particles
      if (w >= 80) {
        for (const p of this.particles) {
          if (!prefs.reducedMotion) {
            p.angle += dt * p.speed * speedMult;
          }
          const orbitR = coreR * (p.radiusFactor * 2.1 + (orbState === "thinking" ? 0.12 : 0));
          const px = cx + Math.cos(p.angle) * orbitR;
          const py = cy + Math.sin(p.angle) * orbitR;
          ctx.fillStyle = `rgba(${primary}, 0.72)`;
          ctx.beginPath();
          ctx.arc(px, py, p.size, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      ctx.restore();
    }
  }

  const heroOrb = new AuraOrb($("orb-canvas"), 24);
  const miniOrb = new AuraOrb($("orb-canvas-mini"), 8);
  let lastFrame = performance.now();

  function animateOrbs(now) {
    if (now - lastFrame < 1000 / (prefs.reducedMotion ? 4 : 30)) {
      requestAnimationFrame(animateOrbs);
      return;
    }
    const dt = Math.min((now - lastFrame) / 1000, 0.05);
    lastFrame = now;
    if (!document.hidden) {
      if (!$("welcome-screen").hidden) heroOrb.draw(dt);
      if (!$("topbar-presence").hidden) miniOrb.draw(dt);
    }
    requestAnimationFrame(animateOrbs);
  }
  requestAnimationFrame(animateOrbs);

  function setOrbState(state, label) {
    orbState = state;
    const labels = {
      idle: "Ready",
      listening: "Listening…",
      thinking: "Thinking…",
      responding: "Responding",
      error: "Attention needed"
    };
    $("presence-state").textContent = label || labels[state] || "Ready";
  }

  // ---------- Safe Markdown Renderer ----------
  function appendInlineMarkdown(parent, text) {
    const tokenRe = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
    let lastIndex = 0;
    let match;
    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > lastIndex) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }
      const token = match[0];
      if (token.startsWith("**") && token.endsWith("**")) {
        const strong = document.createElement("strong");
        strong.textContent = token.slice(2, -2);
        parent.appendChild(strong);
      } else if (token.startsWith("*") && token.endsWith("*")) {
        const em = document.createElement("em");
        em.textContent = token.slice(1, -1);
        parent.appendChild(em);
      } else if (token.startsWith("`") && token.endsWith("`")) {
        const code = document.createElement("code");
        code.textContent = token.slice(1, -1);
        parent.appendChild(code);
      }
      lastIndex = tokenRe.lastIndex;
    }
    if (lastIndex < text.length) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
  }

  function renderMarkdown(container, text) {
    container.replaceChildren();
    const lines = text.replace(/\r\n/g, "\n").split("\n");
    let listEl = null;
    let listType = null;

    const flushList = () => {
      if (listEl) {
        container.appendChild(listEl);
        listEl = null;
        listType = null;
      }
    };

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) {
        flushList();
        continue;
      }
      const ulMatch = line.match(/^[-*•]\s+(.*)$/);
      const olMatch = line.match(/^\d+[.)]\s+(.*)$/);
      if (ulMatch) {
        if (listType !== "ul") {
          flushList();
          listEl = document.createElement("ul");
          listType = "ul";
        }
        const li = document.createElement("li");
        appendInlineMarkdown(li, ulMatch[1]);
        listEl.appendChild(li);
      } else if (olMatch) {
        if (listType !== "ol") {
          flushList();
          listEl = document.createElement("ol");
          listType = "ol";
        }
        const li = document.createElement("li");
        appendInlineMarkdown(li, olMatch[1]);
        listEl.appendChild(li);
      } else {
        flushList();
        const p = document.createElement("p");
        appendInlineMarkdown(p, line);
        container.appendChild(p);
      }
    }
    flushList();
  }

  // ---------- SVG Icon Helpers ----------
  function makeSvg(pathData, viewBox = "0 0 24 24") {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", viewBox);
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.8");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    for (const d of pathData) {
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", d);
      svg.appendChild(path);
    }
    return svg;
  }

  // ---------- UI View & Session Rendering ----------
  function updateViewMode() {
    const session = getActiveSession();
    const hasMessages = Boolean(session && session.messages.length > 0);
    $("welcome-screen").hidden = hasMessages;
    $("chat-viewport").hidden = !hasMessages;
    $("topbar-presence").hidden = !hasMessages;
    $("clear-chat-btn").hidden = !hasMessages;
    $("sensitive-banner").hidden = !(session && session.sensitive);
    renderSessionList();
  }

  function renderSessionList() {
    const list = $("session-list");
    list.replaceChildren();
    if (sessions.length === 0) {
      const empty = document.createElement("li");
      empty.className = "session-empty";
      empty.textContent = "No active conversations yet";
      list.appendChild(empty);
      return;
    }
    for (const s of sessions) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "session-item" + (s.id === activeSessionId ? " active" : "");
      if (s.sensitive) {
        btn.appendChild(makeSvg(["M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"]));
      }
      const span = document.createElement("span");
      span.className = "session-title";
      span.textContent = s.title;
      btn.appendChild(span);
      btn.addEventListener("click", () => {
        if (isBusy) return;
        activeSessionId = s.id;
        renderMessagesFromSession(s);
        updateViewMode();
        closeSidebarOnMobile();
      });
      li.appendChild(btn);
      list.appendChild(li);
    }
  }

  function buildMessageActions(messageText, questionText, turnIndex) {
    const actions = document.createElement("div");
    actions.className = "msg-actions";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "msg-action-btn";
    copyBtn.appendChild(makeSvg(["M9 9h11v11H9z", "M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"]));
    const copyLabel = document.createElement("span");
    copyLabel.textContent = "Copy";
    copyBtn.appendChild(copyLabel);
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(messageText);
        copyLabel.textContent = "Copied";
        setTimeout(() => { copyLabel.textContent = "Copy"; }, 1600);
      } catch {
        copyLabel.textContent = "Unavailable";
      }
    });
    actions.appendChild(copyBtn);

    if (typeof window.speechSynthesis !== "undefined") {
      const speakBtn = document.createElement("button");
      speakBtn.type = "button";
      speakBtn.className = "msg-action-btn";
      speakBtn.appendChild(makeSvg(["M11 5L6 9H2v6h4l5 4V5z", "M15.54 8.46a5 5 0 0 1 0 7.07", "M19.07 4.93a10 10 0 0 1 0 14.14"]));
      const speakLabel = document.createElement("span");
      speakLabel.textContent = "Read aloud";
      speakBtn.appendChild(speakLabel);
      speakBtn.addEventListener("click", () => speakText(messageText));
      actions.appendChild(speakBtn);
    }

    if (questionText) {
      const regenBtn = document.createElement("button");
      regenBtn.type = "button";
      regenBtn.className = "msg-action-btn";
      regenBtn.appendChild(makeSvg(["M23 4v6h-6", "M1 20v-6h6", "M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"]));
      const regenLabel = document.createElement("span");
      regenLabel.textContent = "Regenerate";
      regenBtn.appendChild(regenLabel);
      regenBtn.addEventListener("click", () => {
        if (isBusy) return;
        regenerateTurn(turnIndex);
      });
      actions.appendChild(regenBtn);
    }

    return actions;
  }

  function appendCitations(bubble, pages) {
    if (!pages || !pages.length) return;
    const wrap = document.createElement("div");
    wrap.className = "citations-wrap";
    const seen = new Set();

    for (const p of pages) {
      if (seen.has(p.page)) continue;
      seen.add(p.page);
      const details = document.createElement("details");
      details.className = "citation-item";

      const summary = document.createElement("summary");
      const label = document.createElement("span");
      label.textContent = `Policy reference · PDF page ${p.page}`;
      const link = document.createElement("a");
      link.className = "citation-link";
      link.href = `/manual#page=${p.page}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = `Open page ${p.page}`;
      link.addEventListener("click", e => e.stopPropagation());
      summary.appendChild(label);
      summary.appendChild(link);
      details.appendChild(summary);

      const excerpt = document.createElement("p");
      excerpt.className = "citation-excerpt";
      excerpt.textContent = p.text;
      details.appendChild(excerpt);
      wrap.appendChild(details);
    }
    bubble.appendChild(wrap);
  }

  function createUserMessageElement(text) {
    const row = document.createElement("div");
    row.className = "msg-row user";
    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    const body = document.createElement("div");
    body.className = "msg-body";
    body.textContent = text;
    bubble.appendChild(body);
    row.appendChild(bubble);
    return row;
  }

  function createAssistantMessageElement() {
    const row = document.createElement("div");
    row.className = "msg-row assistant";
    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";

    const header = document.createElement("div");
    header.className = "msg-header";
    const author = document.createElement("span");
    author.className = "msg-author";
    author.textContent = "SAR.AI";
    const tag = document.createElement("span");
    tag.className = "msg-ai-tag";
    tag.textContent = "AI Assistant";
    author.appendChild(tag);
    header.appendChild(author);

    const body = document.createElement("div");
    body.className = "msg-body";

    bubble.appendChild(header);
    bubble.appendChild(body);
    row.appendChild(bubble);
    return { row, bubble, body };
  }

  function renderMessagesFromSession(session) {
    const feed = $("chat");
    feed.replaceChildren();
    session.messages.forEach((m, idx) => {
      if (m.role === "user") {
        feed.appendChild(createUserMessageElement(m.text));
      } else {
        const { row, bubble, body } = createAssistantMessageElement();
        if (m.sensitive) row.classList.add("is-sensitive");
        if (m.error) row.classList.add("is-error");
        renderMarkdown(body, m.text);
        appendCitations(bubble, m.pages);
        if (!m.error) {
          const prevUser = session.messages[idx - 1];
          bubble.appendChild(buildMessageActions(m.text, prevUser ? prevUser.text : "", Math.floor(idx / 2)));
        }
        feed.appendChild(row);
      }
    });
    scrollToBottom(true);
  }

  // ---------- Scrolling ----------
  function scrollToBottom(force = false) {
    const feed = $("chat");
    if (force || !userScrolledUp) {
      feed.scrollTop = feed.scrollHeight;
      userScrolledUp = false;
      $("scroll-bottom-btn").hidden = true;
    }
  }

  $("chat").addEventListener("scroll", () => {
    const feed = $("chat");
    const dist = feed.scrollHeight - feed.scrollTop - feed.clientHeight;
    userScrolledUp = dist > 80;
    $("scroll-bottom-btn").hidden = !userScrolledUp;
  });

  $("scroll-bottom-btn").addEventListener("click", () => scrollToBottom(true));

  // ---------- Ask / Streaming ----------
  const STATUS_LABELS = {
    understanding: "Thinking…",
    reviewing: "Reviewing relevant policies…",
    preparing: "Preparing your response…"
  };

  async function sendQuestion(question, historyOverride = null) {
    if (!question || isBusy) return;
    let session = getActiveSession();
    if (!session) session = createSession();
    if (session.messages.length === 0) {
      session.title = question.length > 42 ? question.slice(0, 42) + "…" : question;
    }

    isBusy = true;
    $("send").disabled = true;
    userScrolledUp = false;
    setOrbState("thinking", "Thinking…");

    const feed = $("chat");
    session.messages.push({ role: "user", text: question });
    feed.appendChild(createUserMessageElement(question));
    updateViewMode();

    const { row, bubble, body } = createAssistantMessageElement();
    const indicator = document.createElement("div");
    indicator.className = "thinking-indicator";
    const dots = document.createElement("div");
    dots.className = "thinking-dots";
    dots.innerHTML = "<span></span><span></span><span></span>";
    const statusText = document.createElement("span");
    statusText.textContent = "Thinking…";
    indicator.appendChild(dots);
    indicator.appendChild(statusText);
    body.appendChild(indicator);
    feed.appendChild(row);
    scrollToBottom(true);

    let fullText = "";
    let pages = [];
    let failed = false;
    let isSensitive = session.sensitive;
    const historyToSend = historyOverride !== null ? historyOverride : session.turns;

    try {
      const res = await fetch("/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          model: $("model").value,
          history: historyToSend
        })
      });
      if (!res.ok) throw new Error("Request failed");

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      const handleLine = line => {
        if (!line.trim()) return;
        const msg = JSON.parse(line);
        if (msg.status && STATUS_LABELS[msg.status]) {
          statusText.textContent = STATUS_LABELS[msg.status];
          $("presence-state").textContent = STATUS_LABELS[msg.status];
        }
        if (msg.sensitive) {
          isSensitive = true;
          session.sensitive = true;
          row.classList.add("is-sensitive");
          $("sensitive-banner").hidden = false;
          renderSessionList();
        }
        if (msg.pages) {
          pages = msg.pages;
        }
        if (msg.token) {
          setOrbState("responding", "Responding");
          fullText += msg.token;
          renderMarkdown(body, fullText);
        }
        if (msg.error) {
          failed = true;
          fullText = msg.error;
          row.classList.add("is-error");
          body.textContent = msg.error;
          setOrbState("error", "Connection issue");
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop();
        lines.forEach(handleLine);
        scrollToBottom(false);
      }
      if (buffer.trim()) handleLine(buffer);

      if (!fullText && !failed) {
        failed = true;
        fullText = "No response received. Please try again.";
        row.classList.add("is-error");
        body.textContent = fullText;
        setOrbState("error", "No response");
      }
    } catch {
      failed = true;
      fullText = "Could not reach SAR.AI backend. Check that app.py and Ollama are running, then try again.";
      row.classList.add("is-error");
      body.textContent = fullText;
      setOrbState("error", "Connection error");
    }

    if (pages.length) appendCitations(bubble, pages);

    const turnIdx = session.turns.length;
    if (!failed) {
      session.turns.push({ question, answer: fullText.slice(0, 700) });
      if (session.turns.length > 4) session.turns.shift();
      bubble.appendChild(buildMessageActions(fullText, question, turnIdx));
      setOrbState("idle", "Ready");
      if (prefs.autoTts) speakText(fullText);
    }

    session.messages.push({
      role: "assistant",
      text: fullText,
      pages,
      sensitive: isSensitive,
      error: failed
    });

    isBusy = false;
    $("send").disabled = false;
    scrollToBottom(false);
  }

  function regenerateTurn(turnIndex) {
    const session = getActiveSession();
    if (!session || isBusy) return;
    const msgIdx = turnIndex * 2;
    const userMsg = session.messages[msgIdx];
    if (!userMsg || userMsg.role !== "user") return;
    const question = userMsg.text;
    session.messages = session.messages.slice(0, msgIdx);
    session.turns = session.turns.slice(0, turnIndex);
    renderMessagesFromSession(session);
    sendQuestion(question, session.turns);
  }

  // ---------- Composer & Controls ----------
  function autoResizeTextarea() {
    const ta = $("q");
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 150) + "px";
    $("char-count").textContent = `${ta.value.length}/500`;
  }

  $("q").addEventListener("input", autoResizeTextarea);
  $("q").addEventListener("keydown", e => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("form").requestSubmit();
    }
  });

  $("form").addEventListener("submit", e => {
    e.preventDefault();
    const question = $("q").value.trim();
    if (!question || isBusy) return;
    if (isListening) stopListening();
    $("q").value = "";
    autoResizeTextarea();
    sendQuestion(question);
  });

  document.querySelectorAll(".suggestion-card").forEach(card => {
    card.addEventListener("click", () => {
      const prompt = card.getAttribute("data-prompt");
      if (!prompt || isBusy) return;
      sendQuestion(prompt);
    });
  });

  function startFreshConversation() {
    if (isBusy) return;
    stopSpeaking();
    createSession();
    $("chat").replaceChildren();
    updateViewMode();
    setOrbState("idle", "Ready");
    $("q").focus();
    closeSidebarOnMobile();
  }

  $("new-chat-btn").addEventListener("click", startFreshConversation);
  $("clear-chat-btn").addEventListener("click", startFreshConversation);
  $("sensitive-reset-btn").addEventListener("click", startFreshConversation);

  // ---------- Model Selector ----------
  function syncModelPill() {
    const sel = $("model");
    const opt = sel.options[sel.selectedIndex];
    $("active-model-pill").textContent = opt ? opt.text : sel.value;
  }
  $("model").addEventListener("change", syncModelPill);
  syncModelPill();

  // ---------- Sidebar Toggle & Theme ----------
  function closeSidebarOnMobile() {
    if (window.innerWidth <= 960) {
      $("app-shell").classList.add("sidebar-collapsed");
      $("sidebar-backdrop").hidden = true;
    }
  }

  $("sidebar-toggle").addEventListener("click", () => {
    const shell = $("app-shell");
    shell.classList.toggle("sidebar-collapsed");
    const collapsed = shell.classList.contains("sidebar-collapsed");
    $("sidebar-backdrop").hidden = collapsed || window.innerWidth > 960;
  });

  $("sidebar-close").addEventListener("click", () => {
    $("app-shell").classList.add("sidebar-collapsed");
    $("sidebar-backdrop").hidden = true;
  });

  $("sidebar-backdrop").addEventListener("click", closeSidebarOnMobile);

  if (window.innerWidth <= 960) {
    $("app-shell").classList.add("sidebar-collapsed");
  }

  $("theme-toggle").addEventListener("click", () => {
    applyTheme(prefs.theme === "dark" ? "light" : "dark");
  });

  // ---------- Local AI Health Check ----------
  async function checkHealth() {
    const card = $("connection-status");
    const text = $("connection-text");
    card.setAttribute("data-state", "checking");
    text.textContent = "Checking Local AI…";
    try {
      const res = await fetch("/health", { cache: "no-store" });
      if (res.ok) {
        card.setAttribute("data-state", "online");
        text.textContent = "Local AI Connected";
      } else {
        card.setAttribute("data-state", "offline");
        text.textContent = "Ollama Offline";
      }
    } catch {
      card.setAttribute("data-state", "offline");
      text.textContent = "Backend Unreachable";
    }
  }

  $("refresh-health").addEventListener("click", checkHealth);
  checkHealth();
  setInterval(checkHealth, 30000);

  // ---------- Voice Interaction (STT & TTS with explicit consent) ----------
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;

  function showVoiceNotice(msg) {
    const el = $("voice-notice");
    el.textContent = msg;
    el.hidden = false;
    setTimeout(() => { el.hidden = true; }, 5500);
  }

  function stopListening() {
    isListening = false;
    $("mic-btn").classList.remove("is-listening");
    $("voice-wave-bar").hidden = true;
    audioLevel = 0;
    if (recognition) {
      try { recognition.stop(); } catch {}
    }
    if (!isBusy) setOrbState("idle", "Ready");
  }

  function startListening() {
    if (!SpeechRec) {
      showVoiceNotice("Speech-to-text is not supported in this browser. Try Chrome or Edge, or type your question.");
      return;
    }
    if (!prefs.voiceConsent) {
      $("consent-modal").hidden = false;
      return;
    }
    try {
      recognition = new SpeechRec();
      recognition.lang = "en-US";
      recognition.interimResults = true;
      recognition.continuous = false;

      const baseText = $("q").value.trim();
      recognition.onstart = () => {
        isListening = true;
        $("mic-btn").classList.add("is-listening");
        $("voice-wave-bar").hidden = false;
        $("voice-wave-text").textContent = "Listening… Speak clearly";
        setOrbState("listening", "Listening…");
      };
      recognition.onresult = event => {
        let transcript = "";
        for (let i = 0; i < event.results.length; i++) {
          transcript += event.results[i][0].transcript;
        }
        $("q").value = (baseText ? baseText + " " : "") + transcript.trim();
        autoResizeTextarea();
      };
      recognition.onerror = event => {
        if (event.error === "not-allowed" || event.error === "service-not-allowed") {
          showVoiceNotice("Microphone permission was denied. Enable microphone access in your browser settings to use voice input.");
        } else if (event.error !== "aborted") {
          showVoiceNotice("Voice input stopped (" + event.error + "). You can continue typing.");
        }
        stopListening();
      };
      recognition.onend = () => stopListening();
      recognition.start();
    } catch {
      showVoiceNotice("Could not start voice input. Please type your message.");
      stopListening();
    }
  }

  $("mic-btn").addEventListener("click", () => {
    if (isListening) stopListening();
    else startListening();
  });
  $("voice-stop-btn").addEventListener("click", stopListening);

  function speakText(text) {
    if (typeof window.speechSynthesis === "undefined") {
      showVoiceNotice("Read-aloud is not supported in this browser.");
      return;
    }
    window.speechSynthesis.cancel();
    const clean = text.replace(/\*\*/g, "").replace(/`/g, "");
    const utter = new SpeechSynthesisUtterance(clean);
    utter.rate = 1.0;
    utter.onstart = () => {
      activeUtterance = utter;
      $("stop-tts-btn").hidden = false;
      if (!isBusy) setOrbState("responding", "Speaking…");
    };
    utter.onend = utter.onerror = () => {
      activeUtterance = null;
      $("stop-tts-btn").hidden = true;
      if (!isBusy && !isListening) setOrbState("idle", "Ready");
    };
    window.speechSynthesis.speak(utter);
  }

  function stopSpeaking() {
    if (typeof window.speechSynthesis !== "undefined") {
      window.speechSynthesis.cancel();
    }
    activeUtterance = null;
    $("stop-tts-btn").hidden = true;
    if (!isBusy && !isListening) setOrbState("idle", "Ready");
  }

  $("stop-tts-btn").addEventListener("click", stopSpeaking);

  // ---------- Modals (Voice Consent & Settings) ----------
  $("consent-accept").addEventListener("click", () => {
    prefs.voiceConsent = true;
    $("setting-voice-consent").checked = true;
    savePrefs();
    $("consent-modal").hidden = true;
    startListening();
  });
  $("consent-decline").addEventListener("click", () => {
    $("consent-modal").hidden = true;
  });

  $("settings-btn").addEventListener("click", () => {
    $("setting-voice-consent").checked = prefs.voiceConsent;
    $("setting-auto-tts").checked = prefs.autoTts;
    $("setting-reduced-motion").checked = prefs.reducedMotion;
    $("settings-modal").hidden = false;
  });
  $("settings-close").addEventListener("click", () => { $("settings-modal").hidden = true; });
  $("settings-done").addEventListener("click", () => { $("settings-modal").hidden = true; });

  $("setting-voice-consent").addEventListener("change", e => {
    prefs.voiceConsent = e.target.checked;
    if (!prefs.voiceConsent && isListening) stopListening();
    savePrefs();
  });
  $("setting-auto-tts").addEventListener("change", e => {
    prefs.autoTts = e.target.checked;
    savePrefs();
  });
  $("setting-reduced-motion").addEventListener("change", e => {
    applyReducedMotion(e.target.checked);
  });
  $("clear-all-sessions").addEventListener("click", () => {
    sessions.length = 0;
    activeSessionId = null;
    $("settings-modal").hidden = true;
    startFreshConversation();
  });

  // ---------- Init ----------
  applyTheme(prefs.theme);
  applyReducedMotion(prefs.reducedMotion);
  updateGreeting();
  createSession();
  updateViewMode();
})();
