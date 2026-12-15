// Formatters referenced by name from AG Grid column definitions.
(function () {
  const fns = (window.dashAgGridFunctions = window.dashAgGridFunctions || {});
  const money = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const price = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 6 });
  const whole = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 0 });
  const missing = (value) => value === null || value === undefined;

  fns.brl = (cents) => (missing(cents) ? "" : (cents < 0 ? "-R$ " : "R$ ") + money.format(Math.abs(cents) / 100));
  fns.price = (e6, isIndex) =>
    missing(e6) ? "" : isIndex ? money.format(e6 / 1e6) + " pts" : "R$ " + price.format(e6 / 1e6);
  fns.qty = (value) => (missing(value) ? "" : whole.format(value));
  fns.pct = (value) => (missing(value) ? "sem dados" : (value > 0 ? "+" : "") + money.format(value) + "%");
  fns.dmy = (iso) => (iso ? iso.split("-").reverse().join("/") : "");
})();
