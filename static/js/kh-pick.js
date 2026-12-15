/* People picker as tags (reference 6): pick a person from the search results and they become a chip
   in the field; the search clears so the next person can be found. Chips keep their hidden input, so
   any number of people survive new searches. Single-choice fields (radio results) keep one chip.
   Works on every search box that loads /people/search/?pick=1 into a results box (HTMX). */
(function () {
  "use strict";
  var SEL = "input[type=search][hx-get*='pick=1']";

  function boxFor(input) {
    if (input.closest(".kh-tagbox")) return input.closest(".kh-tagbox");
    var box = document.createElement("div");
    box.className = "kh-tagbox";
    var chips = document.createElement("ul");
    chips.className = "kh-tagbox__chips";
    chips.setAttribute("aria-label", "انتخاب‌شده‌ها");
    chips.setAttribute("role", "list");
    input.parentNode.insertBefore(box, input);
    box.appendChild(chips);
    box.appendChild(input);
    input.classList.add("kh-tagbox__input");
    input.setAttribute("autocomplete", "off");
    var live = document.createElement("p");
    live.className = "kh-sr-only";
    live.setAttribute("aria-live", "polite");
    box.appendChild(live);
    box.addEventListener("click", function (e) { if (e.target === box || e.target === chips) input.focus(); });
    return box;
  }
  function inputFor(results) {
    if (!results || !results.id) return null;
    return document.querySelector(SEL + "[hx-target='#" + results.id + "']");
  }
  function say(box, text) { var p = box.querySelector("[aria-live]"); if (p) p.textContent = text; }
  function chipsOf(box) { return box.querySelector(".kh-tagbox__chips"); }
  function has(box, name, value) {
    return chipsOf(box).querySelector('[data-name="' + name + '"][data-value="' + value + '"]');
  }
  function initials(text) {
    var parts = text.trim().split(/\s+/);
    return (parts[0] || "").charAt(0) + (parts[1] ? "‌" + parts[1].charAt(0) : "");
  }

  function add(box, ctl) {
    var name = ctl.name, value = ctl.value, single = ctl.type === "radio";
    var label = ctl.closest("label");
    var who = label && label.querySelector("strong") ? label.querySelector("strong").textContent.trim() : value;
    var old = has(box, name, value);
    if (old) {
      old.classList.remove("is-flash"); void old.offsetWidth; old.classList.add("is-flash");
      say(box, who + " از قبل انتخاب شده است");
      return;
    }
    if (single) chipsOf(box).querySelectorAll('[data-name="' + name + '"]').forEach(function (c) { c.remove(); });
    var li = document.createElement("li");
    li.className = "kh-tag";
    li.dataset.name = name;
    li.dataset.value = value;
    li.dataset.single = single ? "1" : "";
    li.innerHTML = '<span class="kh-tag__av" aria-hidden="true"></span><span class="kh-tag__name"></span>' +
      '<button type="button" class="kh-tag__x"><svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="m12 10.587l4.95-4.95l1.414 1.414l-4.95 4.95l4.95 4.95l-1.415 1.414l-4.95-4.95l-4.949 4.95l-1.414-1.415l4.95-4.95l-4.95-4.95L7.05 5.638z"/></svg></button>';
    li.querySelector(".kh-tag__av").textContent = initials(who);
    li.querySelector(".kh-tag__name").textContent = who;
    li.querySelector(".kh-tag__x").setAttribute("aria-label", "حذف " + who);
    if (!single) {
      var hidden = document.createElement("input");
      hidden.type = "hidden";
      hidden.name = name;
      hidden.value = value;
      li.appendChild(hidden);
    }
    chipsOf(box).appendChild(li);
    say(box, who + " اضافه شد");
  }

  function remove(chip) {
    var box = chip.closest(".kh-tagbox"), who = chip.querySelector(".kh-tag__name").textContent;
    if (chip.dataset.single) {
      var form = chip.closest("form");
      var field = form && form.querySelector('input[type=hidden][name="' + chip.dataset.name + '"]');
      if (field) { field.value = ""; field.dispatchEvent(new Event("change", { bubbles: true })); }
    }
    chip.classList.add("is-leaving");
    window.setTimeout(function () { chip.remove(); }, 160);
    say(box, who + " حذف شد");
    box.querySelector(".kh-tagbox__input").focus();
  }

  function reset(input, results) {
    input.value = "";
    if (results) results.innerHTML = "";
    input.focus();
  }

  document.addEventListener("change", function (e) {
    var ctl = e.target;
    if (!ctl.matches || !ctl.matches("[data-kh-pick] input[type=checkbox], [data-kh-pick] input[type=radio]")) return;
    if (!ctl.checked) return;
    var results = ctl.closest("[data-kh-pick]").parentElement;
    var input = inputFor(results);
    if (!input) return;  /* not a tag picker: leave the plain checkbox as it is */
    var box = boxFor(input);
    add(box, ctl);
    ctl.checked = false;
    reset(input, results);
  });

  document.addEventListener("click", function (e) {
    var x = e.target.closest(".kh-tag__x");
    if (x) remove(x.closest(".kh-tag"));
  });

  document.addEventListener("keydown", function (e) {
    var input = e.target;
    if (!input.matches || !input.matches(SEL)) return;
    var box = input.closest(".kh-tagbox");
    if (e.key === "Backspace" && !input.value && box) {
      var last = chipsOf(box).lastElementChild;
      if (last) { e.preventDefault(); remove(last); }
    } else if (e.key === "Enter") {
      e.preventDefault();  /* never submit the whole form from the search box */
      var results = document.querySelector(input.getAttribute("hx-target"));
      var first = results && results.querySelector("[data-kh-pick] input");
      if (first) { first.checked = true; first.dispatchEvent(new Event("change", { bubbles: true })); }
    } else if (e.key === "Escape") {
      var res = document.querySelector(input.getAttribute("hx-target"));
      if (res) res.innerHTML = "";
    }
  });

  /* results already chosen show as chosen */
  document.addEventListener("htmx:afterSwap", function (e) {
    var target = e.detail && e.detail.target;
    if (!target) return;
    var input = inputFor(target);
    if (!input) return;
    var box = boxFor(input);
    target.querySelectorAll("[data-kh-pick] input").forEach(function (ctl) {
      if (has(box, ctl.name, ctl.value)) ctl.closest("label").classList.add("is-picked");
    });
  });

  function prepAll(root) { (root || document).querySelectorAll(SEL).forEach(boxFor); }
  document.addEventListener("DOMContentLoaded", function () { prepAll(); });
  document.addEventListener("htmx:load", function (e) { if (e.target.querySelectorAll) prepAll(e.target); });
})();
