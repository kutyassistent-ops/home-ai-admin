/* Тема применяется до первой отрисовки, чтобы не было вспышки светлого фона. */
(function () {
  try {
    var mode = window.localStorage.getItem("home-ai-theme") || "system";
    var dark =
      mode === "dark" ||
      (mode === "system" &&
        window.matchMedia("(prefers-color-scheme: dark)").matches);
    var root = document.documentElement;
    root.classList.toggle("dark", dark);
    root.style.colorScheme = dark ? "dark" : "light";
  } catch (error) {
    /* localStorage недоступен — остаётся системная тема. */
  }
})();
