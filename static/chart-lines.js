// Player and voter pages: the checkboxes above the chart show or hide its lines.
// Every line is already in the chart, so this only toggles visibility.
// Summary page histogram: radio pills, one group at a time; its dotted average
// lines are layout shapes named by group ("total" is always shown).
(function () {
  var picker = document.querySelector(".line-picker");
  var chart = document.getElementById("history-chart");
  if (!picker || !chart) return;

  function apply() {
    if (!window.Plotly || !chart.data) return;
    var on = {};
    picker.querySelectorAll("input").forEach(function (b) { on[b.value] = b.checked; });
    var vis = chart.data.map(function (t) { return !!on[t.meta]; });
    var shapes = (chart.layout && chart.layout.shapes) || [];
    if (shapes.length) {
      var upd = {};
      shapes.forEach(function (sh, i) {
        upd["shapes[" + i + "].visible"] = sh.name === "total" || !!on[sh.name];
      });
      Plotly.update(chart, { visible: vis }, upd);
    } else {
      Plotly.restyle(chart, { visible: vis });
    }
  }
  picker.addEventListener("change", apply);
  // Browsers can restore checkbox state on back/forward; match the chart to it
  window.addEventListener("pageshow", apply);
})();
