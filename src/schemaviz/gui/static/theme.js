// Runs before the first paint, so that the page does not flash in the wrong theme.
const saved = localStorage.getItem("sv:theme");
if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
