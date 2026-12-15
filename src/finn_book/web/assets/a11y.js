// Two repairs inside third-party components, which expose no property for them.
(function () {
  function repair() {
    // dcc.Upload renders its file input without a name.
    document.querySelectorAll(".upload input[type=file]:not([aria-label])").forEach((input) => {
      input.setAttribute("aria-label", "Escolher o arquivo de backup");
    });
    // dcc.Dropdown makes a hidden (aria-hidden) input its tab stop and takes the visible button out of the
    // tab order. Swap them: the button has the role, the name and the keyboard behaviour.
    document.querySelectorAll(".dash-dropdown-wrapper").forEach((wrapper) => {
      const hidden = wrapper.querySelector("input.dash-dropdown-focus-target");
      const button = wrapper.querySelector("button.dash-dropdown");
      if (!hidden || !button) return;
      if (hidden.getAttribute("tabindex") !== "-1") hidden.setAttribute("tabindex", "-1");
      const wanted = button.disabled ? "-1" : "0";
      if (button.getAttribute("tabindex") !== wanted) button.setAttribute("tabindex", wanted);
    });
  }
  new MutationObserver(repair).observe(document.documentElement, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ["tabindex"],
  });
})();
