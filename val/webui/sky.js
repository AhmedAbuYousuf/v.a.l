/* V.A.L background: the zodiac constellation currently in season, drawn in glowing white.
   Four static SVG layers (dust + lines + star cores, and three halo layers that twinkle by fading
   their opacity), so nothing is re-drawn or re-blurred while it animates. */
"use strict";
(function () {
  // [name, from (month, day), stars {key: [RA°, Dec°, magnitude]}, lines]. Positions are approximate:
  // the sky is blurred, so the shape matters more than arcminutes.
  const SIGNS = [
    ["Capricorn", [12, 22], { a: [304.5, -12.5, 3.6], b: [305.3, -14.8, 3.1], psi: [311.5, -25.3, 4.1], w: [313.0, -26.9, 4.1], z: [321.7, -22.4, 3.7], d: [326.8, -16.1, 2.9], g: [325.0, -16.7, 3.7], i: [320.6, -16.8, 4.3], t: [316.5, -17.2, 4.1] },
      [["a", "b"], ["b", "psi"], ["psi", "w"], ["w", "z"], ["z", "d"], ["d", "g"], ["g", "i"], ["i", "t"], ["t", "b"]]],
    ["Aquarius", [1, 20], { e: [311.9, -9.5, 3.8], b: [322.9, -5.6, 2.9], a: [331.4, -0.3, 3.0], g: [335.4, -1.4, 3.9], z: [337.2, 0.0, 3.7], eta: [338.8, -0.1, 4.0], pi: [336.3, 1.4, 4.6], l: [343.2, -7.6, 3.7], t: [342.4, -13.6, 4.0], d: [343.7, -15.8, 3.3], phi: [348.6, -6.0, 4.2], s88: [347.4, -21.2, 3.7] },
      [["e", "b"], ["b", "a"], ["a", "pi"], ["a", "g"], ["g", "z"], ["z", "eta"], ["g", "l"], ["l", "phi"], ["l", "t"], ["t", "d"], ["d", "s88"]]],
    ["Pisces", [2, 19], { g: [-10.7, 3.3, 3.7], k: [-8.3, 1.3, 4.9], l: [-4.5, 1.8, 4.5], i: [-5.0, 5.6, 4.1], th: [-8.0, 6.4, 4.3], w: [-0.2, 6.9, 4.0], d: [12.2, 7.6, 4.4], e: [15.7, 7.9, 4.3], z: [18.4, 7.6, 5.2], mu: [19.9, 6.1, 4.8], nu: [25.4, 5.5, 4.4], a: [30.5, 2.8, 3.8], o: [26.3, 9.2, 4.3], eta: [22.9, 15.3, 3.6], phi: [18.4, 24.6, 4.7], u: [19.9, 27.3, 4.7], t: [17.9, 30.1, 4.5] },
      [["g", "k"], ["k", "l"], ["l", "i"], ["i", "th"], ["th", "g"], ["i", "w"], ["w", "d"], ["d", "e"], ["e", "z"], ["z", "mu"], ["mu", "nu"], ["nu", "a"], ["a", "o"], ["o", "eta"], ["eta", "phi"], ["phi", "u"], ["u", "t"], ["t", "phi"]]],
    ["Aries", [3, 21], { c41: [42.5, 27.3, 3.6], a: [31.8, 23.5, 2.0], b: [28.7, 20.8, 2.6], g: [28.4, 19.3, 3.9] },
      [["c41", "a"], ["a", "b"], ["b", "g"]]],
    ["Taurus", [4, 20], { ald: [69.0, 16.5, 0.9], b: [81.6, 28.6, 1.7], z: [84.4, 21.1, 3.0], th: [67.2, 15.9, 3.4], g: [65.0, 15.6, 3.7], d: [65.7, 17.5, 3.8], e: [67.2, 19.2, 3.5], l: [60.2, 12.5, 3.4], ple: [56.9, 24.1, 2.9], o: [51.2, 9.0, 3.6] },
      [["l", "g"], ["g", "d"], ["d", "e"], ["e", "b"], ["g", "th"], ["th", "ald"], ["ald", "z"], ["l", "o"], ["d", "ple"]]],
    ["Gemini", [5, 21], { cas: [113.6, 31.9, 1.6], pol: [116.3, 28.0, 1.1], g: [99.4, 16.4, 1.9], e: [101.0, 25.1, 3.0], mu: [95.7, 22.5, 2.9], eta: [93.7, 22.5, 3.3], d: [110.0, 22.0, 3.5], z: [106.0, 20.6, 3.8], k: [116.1, 24.4, 3.6], t: [107.8, 30.2, 4.4], xi: [101.3, 12.9, 3.4] },
      [["cas", "t"], ["t", "e"], ["e", "mu"], ["mu", "eta"], ["pol", "k"], ["pol", "d"], ["d", "z"], ["z", "g"], ["g", "xi"], ["cas", "pol"], ["t", "d"]]],
    ["Cancer", [6, 21], { a: [134.6, 11.9, 4.3], b: [124.1, 9.2, 3.5], d: [131.2, 18.2, 3.9], g: [130.8, 21.5, 4.7], i: [131.7, 28.8, 4.0] },
      [["b", "d"], ["d", "a"], ["d", "g"], ["g", "i"]]],
    ["Leo", [7, 23], { reg: [152.1, 12.0, 1.4], den: [177.3, 14.6, 2.1], g: [155.0, 19.8, 2.0], d: [168.5, 20.5, 2.6], th: [168.6, 15.4, 3.3], eta: [151.8, 16.8, 3.5], z: [154.2, 23.4, 3.4], mu: [148.2, 26.0, 3.9], e: [146.5, 23.8, 3.0] },
      [["reg", "eta"], ["eta", "g"], ["g", "z"], ["z", "mu"], ["mu", "e"], ["g", "d"], ["d", "den"], ["den", "th"], ["th", "reg"], ["th", "d"]]],
    ["Virgo", [8, 23], { spi: [201.3, -11.2, 1.0], g: [190.4, -1.4, 2.7], e: [195.5, 11.0, 2.8], d: [193.9, 3.4, 3.4], z: [203.7, -0.6, 3.4], b: [177.7, 1.8, 3.6], eta: [185.0, -0.7, 3.9], th: [197.5, -5.5, 4.4], s109: [221.6, 1.9, 3.7], mu: [220.8, -5.7, 3.9] },
      [["b", "eta"], ["eta", "g"], ["g", "d"], ["d", "e"], ["g", "th"], ["th", "spi"], ["d", "z"], ["z", "spi"], ["z", "s109"], ["spi", "mu"]]],
    ["Libra", [9, 23], { a: [222.7, -16.0, 2.8], b: [229.3, -9.4, 2.6], g: [233.9, -14.8, 3.9], s: [226.0, -25.3, 3.3], u: [234.3, -28.1, 3.6], t: [234.7, -29.8, 3.7] },
      [["a", "b"], ["b", "g"], ["g", "a"], ["a", "s"], ["g", "u"], ["u", "t"]]],
    ["Scorpio", [10, 23], { b: [241.4, -19.8, 2.6], d: [240.1, -22.6, 2.3], pi: [239.7, -26.1, 2.9], s: [245.3, -25.6, 2.9], ant: [247.4, -26.4, 1.0], t: [249.0, -28.2, 2.8], e: [252.5, -34.3, 2.3], mu: [253.0, -38.0, 3.0], z: [254.7, -42.4, 3.6], eta: [258.0, -43.2, 3.3], th: [264.3, -43.0, 1.9], i: [266.9, -40.1, 3.0], k: [265.6, -39.0, 2.4], l: [263.4, -37.1, 1.6], u: [262.7, -37.3, 2.7] },
      [["b", "d"], ["d", "pi"], ["d", "s"], ["s", "ant"], ["ant", "t"], ["t", "e"], ["e", "mu"], ["mu", "z"], ["z", "eta"], ["eta", "th"], ["th", "i"], ["i", "k"], ["k", "l"], ["l", "u"]]],
    ["Sagittarius", [11, 22], { g: [271.5, -30.4, 3.0], d: [275.3, -29.8, 2.7], e: [276.0, -34.4, 1.9], l: [277.0, -25.4, 2.8], phi: [281.4, -27.0, 3.2], s: [283.8, -26.3, 2.1], t: [286.7, -27.7, 3.3], z: [285.7, -29.9, 2.6], mu: [273.4, -21.1, 3.9], eta: [274.4, -36.8, 3.1], xi: [284.4, -21.1, 3.5], o: [286.2, -21.7, 3.8], pi: [287.4, -21.0, 2.9] },
      [["g", "d"], ["g", "e"], ["d", "e"], ["e", "z"], ["z", "phi"], ["phi", "d"], ["d", "l"], ["l", "phi"], ["phi", "s"], ["s", "t"], ["t", "z"], ["l", "mu"], ["e", "eta"], ["s", "xi"], ["xi", "o"], ["o", "pi"]]],
  ];

  function signFor(date) {
    const md = (date.getMonth() + 1) * 100 + date.getDate();
    let pick = SIGNS[0];                                         // Capricorn wraps past New Year
    SIGNS.forEach((s) => { const f = s[1][0] * 100 + s[1][1]; if (f !== 1222 && md >= f) pick = s; });
    return md >= 1222 || md < 120 ? SIGNS[0] : pick;
  }

  // fit the figure into the area right of the sidebar, keeping its shape
  function layout(stars) {
    const keys = Object.keys(stars), dec0 = keys.reduce((a, k) => a + stars[k][1], 0) / keys.length;
    const cos = Math.cos((dec0 * Math.PI) / 180);
    const pts = {}; keys.forEach((k) => (pts[k] = [-stars[k][0] * cos, -stars[k][1]]));  // east is left on the sky
    const xs = keys.map((k) => pts[k][0]), ys = keys.map((k) => pts[k][1]);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const W = 62, H = 74, aspect = 1.6;                           // percent of the window; a wide window
    const sc = Math.min(W / Math.max(x1 - x0, 1e-3), (H * aspect) / Math.max(y1 - y0, 1e-3) / 1);
    const out = {};
    keys.forEach((k) => {
      const x = 30 + (W - (x1 - x0) * sc) / 2 + (pts[k][0] - x0) * sc;
      const y = 12 + (H - ((y1 - y0) * sc) / aspect) / 2 + ((pts[k][1] - y0) * sc) / aspect;
      out[k] = [+x.toFixed(2), +y.toFixed(2), stars[k][2]];
    });
    return out;
  }

  function rand(seed) { return () => ((seed = (seed * 16807) % 2147483647) / 2147483647); }
  const DEFS = '<defs><radialGradient id="wh"><stop offset="0" stop-color="#FFFFFF" stop-opacity="0.55"/><stop offset="0.35" stop-color="#F1ECFF" stop-opacity="0.16"/><stop offset="1" stop-color="#F1ECFF" stop-opacity="0"/></radialGradient>'
    + '<radialGradient id="wc"><stop offset="0" stop-color="#FFFFFF" stop-opacity="1"/><stop offset="0.45" stop-color="#FFFFFF" stop-opacity="0.55"/><stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/></radialGradient>'
    + '<radialGradient id="wd"><stop offset="0" stop-color="#FFFFFF" stop-opacity="0.95"/><stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/></radialGradient></defs>';
  const svg = (body) => 'url("data:image/svg+xml;charset=utf-8,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%">' + DEFS + body + "</svg>") + '")';

  function draw(sign) {
    const P = layout(sign[2]), r = rand(11);
    let base = "";
    for (let n = 0; n < 150; n++) {
      const rad = [1.2, 1.4, 1.6, 1.9, 2.3, 2.8][Math.floor(r() * 6)];
      base += `<circle cx="${(r() * 100).toFixed(1)}%" cy="${(r() * 100).toFixed(1)}%" r="${rad}" fill="url(#wd)" opacity="${(0.15 + r() * 0.4).toFixed(2)}"/>`;
    }
    sign[3].forEach(([a, b]) => {
      const [x1, y1] = P[a], [x2, y2] = P[b];
      [[12, 0.03], [5, 0.07], [2, 0.16]].forEach(([w, o]) => {
        base += `<line x1="${x1}%" y1="${y1}%" x2="${x2}%" y2="${y2}%" stroke="rgba(255,255,255,${o})" stroke-width="${w}" stroke-linecap="round"/>`;
      });
    });
    const halos = ["", "", ""];
    Object.keys(P).forEach((k, n) => {
      const [x, y, m] = P[k];
      const halo = Math.max(10, 34 - (m - 1.8) * 7).toFixed(1), core = Math.max(2.2, 7 - (m - 1.8) * 1.4).toFixed(1);
      base += `<circle cx="${x}%" cy="${y}%" r="${core}" fill="url(#wc)"/>`;
      halos[n % 3] += `<circle cx="${x}%" cy="${y}%" r="${halo}" fill="url(#wh)"/>`;
    });
    const layers = document.querySelectorAll(".sky > i");
    [base, ...halos].forEach((body, i) => { if (layers[i]) layers[i].style.backgroundImage = svg(body); });
    const sky = document.querySelector(".sky");
    if (sky) sky.dataset.sign = sign[0];
  }

  let shown = "";
  function update() {
    const s = signFor(new Date());
    if (s[0] !== shown) { shown = s[0]; draw(s); }
  }
  window.VAL_SKY = { signFor: (d) => signFor(d)[0], update };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", update); else update();
  setInterval(update, 60 * 60 * 1000);                           // a new sign at midnight, within the hour
})();
