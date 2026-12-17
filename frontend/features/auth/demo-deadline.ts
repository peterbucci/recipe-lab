// Background tabs can suspend timers across a reset. Check the absolute
// deadline again when the browser restores the page or brings it forward.
export function watchDemoDeadline(expiresAt: string, onExpiry: () => void) {
  const deadline = Date.parse(expiresAt);
  let timer: number;
  function stop() {
    window.clearTimeout(timer);
    window.removeEventListener("focus", check);
    window.removeEventListener("pageshow", check);
    document.removeEventListener("visibilitychange", check);
  }
  function check() {
    window.clearTimeout(timer);
    const remaining = deadline - Date.now();
    if (remaining > 0) {
      timer = window.setTimeout(check, Math.min(remaining, 86_400_000));
    } else {
      stop();
      onExpiry();
    }
  }
  window.addEventListener("focus", check);
  window.addEventListener("pageshow", check);
  document.addEventListener("visibilitychange", check);
  check();
  return stop;
}
