/* Shipped by course_maintenance with every standalone scene: shows a reader who looks at a scene
   without touching it that its parts can be dragged or tapped.

   A scene marks elements with data-hint="drag" or data-hint="tap"; data-hint-first picks the one to show.
   While a drag is acted out, the element gets "visualization-hint" events with detail {phase, dx, dy}
   (phase "start" | "move" | "end", offsets in px from where it was), so it can follow the hand.

   Readers who drag or tap by themselves never see the hint again, on any scene of the site. */
(() => {
  const STORAGE_KEY = "course-visualization-hints"; // {drag: times shown, tap: times shown}
  const MAX_SHOWN = 3;      // doing it once also counts as this many
  const KINDS = ["drag", "tap"]; // tapping is suggested only to readers who know dragging
  const STARE = 6000;       // ms of looking without scrolling or touching anything
  const REACH = 56;         // px the hand drags
  const CYCLES = 2;
  const CYCLE = { drag: 2800, tap: 1700 }; // ms
  const TEXTS = {
    en: { drag: "Drag me", tap: "Tap me" },
    ru: { drag: "Перетащи меня", tap: "Нажми на меня" },
    ro: { drag: "Trage-mă", tap: "Apasă-mă" },
  };
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

  let shown = {}; // also the fallback when storage is blocked
  const load = () => { try { shown = JSON.parse(localStorage.getItem(STORAGE_KEY)) ?? shown; } catch {} };
  const record = (kind, times) => {
    load();
    shown = { ...shown, [kind]: times };
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(shown)); } catch {}
  };
  const count = (kind) => Number(shown[kind]) || 0;

  const triedHere = new Set(); // each kind once per page load
  function next() {
    load();
    for (const kind of KINDS) {
      const all = `[data-hint="${kind}"]`;
      const target = document.querySelector(`${all}[data-hint-first]`) ?? document.querySelector(all);
      if (!target) continue;
      if (count(kind) < MAX_SHOWN) return triedHere.has(kind) ? null : { kind, target };
    }
    return null;
  }

  /* Acting it out */
  const css = `
    .visualization-hint { position: fixed; left: 0; top: 0; z-index: 10; pointer-events: none; }
    .visualization-hint > * { position: absolute; left: 0; top: 0; }
    .visualization-hint .ring { width: 44px; height: 44px; margin: -22px; border: 3px solid var(--hint-tone); border-radius: 50%; }
    .visualization-hint svg { width: 40px; height: 40px; margin: -3px 0 0 -15px; transform-origin: 15px 3px;
      filter: drop-shadow(0 2px 3px rgb(0 0 0 / .45)); }
    .visualization-hint .text { font: 600 14px/1 system-ui, sans-serif; white-space: nowrap; padding: 8px 12px;
      border-radius: 99px; color: #fff; background: #2f6fde; box-shadow: 0 2px 8px rgb(0 0 0 / .35); }`;
  const hand = `<svg viewBox="0 0 24 24"><path fill="#fff" stroke="#1b2130" stroke-width="1.3" stroke-linejoin="round"
    d="M9 2a2 2 0 0 1 2 2v7l6.5 1.4a2.5 2.5 0 0 1 2 2.9l-.9 4.7a2.5 2.5 0 0 1-2.4 2H10a3 3 0 0 1-2.3-1.1L3.3 15.6a1.7 1.7 0 0 1 2.5-2.3L7 14.4V4a2 2 0 0 1 2-2Z"/></svg>`;
  const ease = (t) => { t = Math.max(0, Math.min(1, t)); return t * t * (3 - 2 * t); };
  let running = null; // stops the hint; its argument says whether a dragged element goes back

  function play({ kind, target }) {
    triedHere.add(kind);
    record(kind, count(kind) + 1);
    const overlay = document.createElement("div");
    overlay.className = "visualization-hint";
    overlay.setAttribute("aria-hidden", "true");
    overlay.style.setProperty("--hint-tone", "#5b95f5");
    const texts = TEXTS[document.documentElement.lang.slice(0, 2)] ?? TEXTS.en;
    overlay.innerHTML = `<style>${css}</style><div class="ring"></div>${hand}<div class="text">${texts[kind]}</div>`;
    document.body.append(overlay);
    const ring = overlay.querySelector(".ring"), pointer = overlay.querySelector("svg"), text = overlay.querySelector(".text");

    const box = target.getBoundingClientRect(), x = box.x + box.width / 2, y = box.y + box.height / 2;
    const toMiddle = x > innerWidth / 2 ? -1 : 1;
    const tell = (phase, dx = 0, dy = 0) => {
      if (kind === "drag") target.dispatchEvent(new CustomEvent("visualization-hint", { detail: { phase, dx, dy } }));
    };
    const half = text.offsetWidth / 2, above = y - 76 > 4;
    const place = (el, px, py, scale = 1) => { el.style.transform = `translate(${px}px, ${py}px) scale(${scale})`; };
    place(text, Math.max(4, Math.min(innerWidth - 2 * half - 4, x - half)), above ? y - 76 : y + 52);

    let frame = 0, began = 0;
    const length = CYCLES * CYCLE[kind];
    const stop = (goBack = true) => {
      cancelAnimationFrame(frame);
      running = null;
      if (goBack) tell("move");
      tell("end");
      overlay.remove();
      restart();
    };
    running = stop;
    tell("start");

    function step(now) {
      began ||= now;
      const time = Math.max(0, now - began);
      if (time >= length) return stop();
      const t = (time % CYCLE[kind]) / CYCLE[kind];
      const press = ease(t / 0.18) - ease((t - 0.82) / 0.18); // approach, hold, let go
      const away = kind === "drag" && !reducedMotion ? Math.sin(Math.PI * ease((t - 0.2) / 0.6)) : 0;
      const dx = toMiddle * REACH * away, dy = -REACH * 0.4 * away;
      if (!reducedMotion) tell("move", dx, dy);
      const lift = reducedMotion ? 0 : (1 - press) * 14;
      place(pointer, x + dx + lift, y + dy + lift, 1.15 - 0.15 * press);
      place(ring, x + dx, y + dy, reducedMotion ? 1 : 1.5 - 0.5 * press);
      ring.style.opacity = reducedMotion ? 1 : press;
      overlay.style.opacity = Math.min(1, time / 250, (length - time) / 250);
      frame = requestAnimationFrame(step);
    }
    frame = requestAnimationFrame(step);
  }

  /* Waiting for a stare */
  let timer = 0, watched = null, inView = false;
  const observer = new IntersectionObserver((entries) => {
    inView = entries.at(-1).isIntersecting;
    if (!inView) running?.();
    restart();
  }, { threshold: 0.6 }); // not 1: rounding, or the figure's edge, can hide a sliver of the element

  function restart() {
    clearTimeout(timer);
    if (running) return;
    const hint = next();
    if (hint?.target !== watched) {
      if (watched) observer.unobserve(watched);
      watched = hint?.target ?? null;
      inView = false;
      if (watched) observer.observe(watched); // reports back, which restarts the wait
      return;
    }
    if (hint && inView && !document.hidden) timer = setTimeout(() => { if (!running) play(hint); }, STARE);
  }

  const hintOf = (event) => event.target.closest?.("[data-hint]");
  addEventListener("pointerdown", (event) => {
    if (!event.isTrusted) return;
    const el = hintOf(event);
    if (el?.dataset.hint === "drag") record("drag", MAX_SHOWN);
    running?.(!el || el !== watched); // a grabbed element stays under the finger
    restart();
  }, true);
  addEventListener("click", (event) => {
    if (event.isTrusted && hintOf(event)?.dataset.hint === "tap") { record("tap", MAX_SHOWN); restart(); }
  }, true);
  addEventListener("keydown", (event) => {
    if (event.key.startsWith("Arrow") && hintOf(event)?.dataset.hint === "drag") record("drag", MAX_SHOWN);
    running?.();
    restart();
  }, true);
  const scrolled = () => { if (!running) restart(); };
  addEventListener("scroll", scrolled, { passive: true });
  try { if (parent !== window) parent.addEventListener("scroll", scrolled, { passive: true }); } catch {}
  document.addEventListener("visibilitychange", () => { if (document.hidden) running?.(); restart(); });
  restart();
})();
