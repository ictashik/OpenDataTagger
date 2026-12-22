// Applies a stored theme choice before the first paint. Keep the key in step with src/theme/theme.ts.
(function () {
  try {
    var theme = window.localStorage.getItem("odt.theme");
    if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
  } catch {
    // Storage can be blocked. The system theme then applies.
  }
})();
