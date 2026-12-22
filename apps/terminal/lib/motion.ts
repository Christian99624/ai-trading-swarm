/** Movement that CSS alone cannot do: closing windows and the highlight that slides between switch items.
 *  Durations and curves live in app/globals.css («Motion»). */

const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

const LEAVE_MS = 170; // a little over the longest closing animation in globals.css

/**
 * Ref for a window or a drop-down that should fade out when it closes. React removes the real one at once, so nothing
 * in it can be pressed twice (order confirmations use this); what fades is a lifeless copy.
 */
export function leaving(el: HTMLElement | null) {
  if (!el) return;
  return () => {
    const parent = el.parentNode;
    if (!parent || still()) return;
    const copy = el.cloneNode(true) as HTMLElement;
    // cloneNode drops what canvases show and what was typed
    const canvases = copy.querySelectorAll("canvas");
    el.querySelectorAll("canvas").forEach((c, i) => { if (c.width && c.height) canvases[i].getContext("2d")?.drawImage(c, 0, 0); });
    const fields = copy.querySelectorAll<HTMLInputElement>("input, select, textarea");
    el.querySelectorAll<HTMLInputElement>("input, select, textarea").forEach((f, i) => { if (f.type !== "file") fields[i].value = f.value; });
    const scrolled = [el, ...el.querySelectorAll<HTMLElement>("*")].map((n) => n.scrollTop);
    copy.inert = true;
    copy.setAttribute("aria-hidden", "true");
    copy.classList.add("leaving");
    queueMicrotask(() => {
      // still there: a development double call of the ref; parent gone: the whole page around it changed
      if (el.isConnected || !parent.isConnected) return;
      parent.appendChild(copy);
      [copy, ...copy.querySelectorAll<HTMLElement>("*")].forEach((n, i) => { if (scrolled[i]) n.scrollTop = scrolled[i]; });
      setTimeout(() => copy.remove(), LEAVE_MS);
    });
  };
}

const chosen = new WeakMap<Element, HTMLElement>();

/**
 * Ref for the chosen item of a switch, tab row or menu (`ref={on ? slide : undefined}`): its highlight, drawn as a
 * pseudo-element, slides over from the item chosen before in the same group.
 */
export function slide(el: HTMLElement | null) {
  const group = el?.parentElement;
  if (!el || !group) return;
  const from = chosen.get(group);
  chosen.set(group, el);
  if (!from || from === el || from.parentElement !== group || still()) return;
  const a = from.getBoundingClientRect(), b = el.getBoundingClientRect();
  if (!a.width || !b.width) return;
  el.animate(
    [{ transform: `translate(${a.left - b.left}px, ${a.top - b.top}px) scale(${a.width / b.width}, ${a.height / b.height})` },
      { transform: "none" }],
    { duration: 240, easing: "cubic-bezier(.3,.7,.2,1)", pseudoElement: el.matches(".tab, .topnav-tab") ? "::after" : "::before" });
}

/** Runs a change of the whole page (light / dark) as one cross-fade where the browser can. */
export function crossfade(change: () => void) {
  if (typeof document === "undefined" || !document.startViewTransition || still()) change();
  else document.startViewTransition(change).ready.catch(() => {}); // skipped (hidden page, a second press): the change itself is made
}
