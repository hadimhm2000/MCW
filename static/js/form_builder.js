/* Form builder (map 11.3): a small Alpine component. Drag a type onto a step, drag fields to reorder
   or move them between steps; the arrow buttons do the same without a mouse. The server validates. */
(function () {
  "use strict";
  var COND = ["choice", "multichoice", "checkbox"];
  var seq = 0;

  function load(id) {
    var el = document.getElementById(id);
    return el ? JSON.parse(el.textContent) : null;
  }

  function toEdit(f) {
    var c = f.show_if || {};
    return {
      _id: ++seq, key: f.key || "", type: f.type || "text", label: f.label || "",
      required: !!f.required, unit: f.unit || "", help: f.help || "",
      optionsText: (f.options || []).join("\n"), columnsText: (f.columns || []).join("\n"),
      condField: c.field || "", condValue: c.value || "",
      minToday: !!f.min_today,
      daysFrom: (f.days_between || [])[0] || "", daysTo: (f.days_between || [])[1] || ""
    };
  }

  function lines(text) {
    return String(text || "").split("\n").map(function (s) { return s.trim(); }).filter(Boolean);
  }

  window.khFormBuilder = function () {
    var schema = load("kh-schema") || { steps: [] };
    return {
      types: load("kh-types") || {},
      steps: (schema.steps.length ? schema.steps : [{ title: "مرحله ۱", fields: [] }]).map(function (s) {
        return { title: s.title || "", fields: (s.fields || []).map(toEdit) };
      }),
      current: 0,
      dirty: false,
      dragging: null,

      addStep: function () {
        this.steps.push({ title: "مرحله " + (this.steps.length + 1).toLocaleString("fa-IR"), fields: [] });
        this.current = this.steps.length - 1;
        this.dirty = true;
      },
      removeStep: function (si) {
        if (this.steps[si].fields.length && !window.confirm("فیلدهای این مرحله هم حذف می‌شوند. ادامه می‌دهید؟")) return;
        this.steps.splice(si, 1);
        this.current = 0;
        this.dirty = true;
      },
      addField: function (si, type, at) {
        var f = toEdit({ type: type, label: this.types[type] || "", key: "f" + Date.now().toString(36) + (++seq) });
        var list = this.steps[si].fields;
        list.splice(at === undefined ? list.length : at, 0, f);
        this.dirty = true;
      },
      removeField: function (si, fi) { this.steps[si].fields.splice(fi, 1); this.dirty = true; },
      move: function (si, fi, d) {
        var list = this.steps[si].fields, to = fi + d;
        if (to < 0 || to >= list.length) return;
        list.splice(to, 0, list.splice(fi, 1)[0]);
        this.dirty = true;
      },
      dragNew: function (type) { this.dragging = { type: type }; },
      dragField: function (si, fi) { this.dragging = { si: si, fi: fi }; },
      drop: function (si, at) {
        var d = this.dragging;
        this.dragging = null;
        if (!d) return;
        if (d.type) { this.addField(si, d.type, at); return; }
        var field = this.steps[d.si].fields.splice(d.fi, 1)[0];
        if (d.si === si && d.fi < at) at -= 1;
        this.steps[si].fields.splice(at, 0, field);
        this.dirty = true;
      },
      /* date fields before this one (for an automatic day count) */
      dates: function (si, fi) {
        var out = [];
        for (var s = 0; s <= si; s++) {
          var list = this.steps[s].fields, end = s === si ? fi : list.length;
          for (var i = 0; i < end; i++) if (list[i].type === "date" && list[i].key) out.push({ key: list[i].key, label: list[i].label });
        }
        return out;
      },
      /* fields before this one that a condition can refer to */
      sources: function (si, fi) {
        var out = [];
        for (var s = 0; s <= si; s++) {
          var list = this.steps[s].fields, end = s === si ? fi : list.length;
          for (var i = 0; i < end; i++) {
            if (COND.indexOf(list[i].type) >= 0 && list[i].key) out.push({ key: list[i].key, label: list[i].label });
          }
        }
        return out;
      },
      json: function () {
        return JSON.stringify({
          steps: this.steps.map(function (s) {
            return {
              title: s.title,
              fields: s.fields.map(function (f) {
                var out = { key: f.key, type: f.type, label: f.label, required: f.required };
                if (f.help) out.help = f.help;
                if (f.type === "number" && f.unit) out.unit = f.unit;
                if (f.type === "choice" || f.type === "multichoice") out.options = lines(f.optionsText);
                if (f.type === "table") out.columns = lines(f.columnsText);
                if (f.type === "date" && f.minToday) out.min_today = true;
                if (f.type === "number" && f.daysFrom && f.daysTo) out.days_between = [f.daysFrom, f.daysTo];
                if (f.condField) out.show_if = { field: f.condField, value: f.condValue };
                return out;
              })
            };
          })
        });
      }
    };
  };
})();
