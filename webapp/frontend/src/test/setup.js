import "@testing-library/jest-dom/vitest";

// jsdom nunca implementó matchMedia (gap conocido) -- App.jsx lo usa para
// arrancar en dark mode si el sistema lo prefiere, así que sin este stub
// cualquier test que monte <App/> explota al montar.
if (!window.matchMedia) {
  window.matchMedia = (query) => ({
    // reduced-motion en true a propósito (no solo el default false): sin
    // esto, AnimatedNumber (components/ui/animated-number.jsx) arranca en 0
    // y depende de frames de spring que jsdom no corre en el tiempo del
    // test -- los asserts sobre el texto formateado fallarían siempre.
    matches: query.includes("prefers-reduced-motion"),
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
}

// jsdom tampoco implementa la Pointer Capture API ni scrollIntoView -- Radix
// Select (SelectMes y cualquier otro <Select>) las llama al abrir/cerrar el
// listbox, así que cualquier test que haga click en un combobox explota sin
// esto con "target.hasPointerCapture is not a function".
if (!Element.prototype.hasPointerCapture) {
  Element.prototype.hasPointerCapture = () => false;
}
if (!Element.prototype.setPointerCapture) {
  Element.prototype.setPointerCapture = () => {};
}
if (!Element.prototype.releasePointerCapture) {
  Element.prototype.releasePointerCapture = () => {};
}
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}
