// The person at the desk, drawn as flat SVG.
//
// The person is the assistant. One function draws it from a "look" (outfit,
// colours, hair, face shape and extras), so the same drawing is used in the
// home scene, on the phone, in the Settings preview and on the check page
// (characters.html). Every part is placed from the shape of the head, so each
// hair style fits each face shape.
//
// All numbers are in the scene's own units (the scene is 1280 by 800). The
// person sits at x = 660, with the head around y = 410.

export const CHOICES = {
  outfit: ["sweater", "tshirt", "shirt", "hoodie"],
  hair: ["short", "long", "bun", "curly", "none"],
  face: ["round", "oval", "square"],
};

export const LABELS = {
  sweater: "Sweater", tshirt: "T-shirt", shirt: "Collared shirt", hoodie: "Hoodie",
  short: "Short", long: "Long", bun: "Bun", curly: "Curly", none: "None",
  round: "Round", oval: "Oval", square: "Square",
};

export const PRESETS = {
  outfit_colour: ["#F4A259", "#E4572E", "#3E8E5A", "#F2EFE6", "#4A6FA5", "#A23E6B"],
  skin: ["#F6D7BE", "#F1C9A5", "#DDA87A", "#C68642", "#8D5524", "#5C3A21"],
  hair_colour: ["#1B1B1B", "#4A2F1B", "#8A3B1E", "#C9A45C", "#9AA3AF"],
};

export const COLOUR_NAMES = {
  "#F4A259": "Orange", "#E4572E": "Red", "#3E8E5A": "Green", "#F2EFE6": "Cream",
  "#4A6FA5": "Blue", "#A23E6B": "Berry",
  "#F6D7BE": "Skin tone 1", "#F1C9A5": "Skin tone 2", "#DDA87A": "Skin tone 3",
  "#C68642": "Skin tone 4", "#8D5524": "Skin tone 5", "#5C3A21": "Skin tone 6",
  "#1B1B1B": "Black", "#4A2F1B": "Dark brown", "#8A3B1E": "Auburn", "#C9A45C": "Blond",
  "#9AA3AF": "Grey",
};

export const DEFAULT_LOOK = {
  outfit: "sweater", outfit_colour: "#F4A259", skin: "#C68642",
  hair: "short", hair_colour: "#1B1B1B", face: "round",
  glasses: false, beard: false, cap: false,
};

const INK = "#1B1B1B";
const CREAM = "#FBF7EC";
const NAVY = "#0F2238";
const HEX = /^#[0-9a-f]{6}$/i;

// Width, height and corner of the head for each face shape.
const FACES = { round: [76, 76, 38], oval: [68, 84, 34], square: [76, 78, 18] };

function headBox(face) {
  const [w, h, r] = FACES[face] || FACES.round;
  return { x: 660 - w / 2, y: 410 - h / 2, w, h, r, x2: 660 + w / 2, y2: 410 + h / 2 };
}

// How light a colour is, from 0 (black) to 1 (white).
export function lightness(hex) {
  const part = (i) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * part(1) + 0.7152 * part(3) + 0.0722 * part(5);
}

// A look with every missing or odd value replaced by the default.
export function cleanLook(look = {}) {
  const clean = { ...DEFAULT_LOOK };
  for (const key of ["outfit", "hair", "face"]) {
    if (CHOICES[key].includes(look[key])) clean[key] = look[key];
  }
  for (const key of ["outfit_colour", "skin", "hair_colour"]) {
    if (HEX.test(look[key] || "")) clean[key] = look[key].toUpperCase();
  }
  for (const key of ["glasses", "beard", "cap"]) clean[key] = !!look[key];
  return clean;
}

// --- hair ----------------------------------------------------------------------------------

// The outline of the hair: the head's own outline, a little larger, down to the temples.
function hairOutline(H) {
  const xl = H.x - 4, xr = H.x2 + 4, yt = H.y - 8;
  const r = Math.min(H.r + 4, (xr - xl) / 2);
  return { xl, xr, yt, r };
}

function shortHair(H) {
  const { xl, xr, yt, r } = hairOutline(H);
  return `<path d="M${xl} 410 V${yt + r} A${r} ${r} 0 0 1 ${xl + r} ${yt} H${xr - r} A${r} ${r} 0 0 1 ${xr} ${yt + r} V410 Q${xr - 8} 384 660 386 Q${xl + 8} 384 ${xl} 410Z"/>`;
}

function curlyHair(H) {
  const { xl, xr, yt } = hairOutline(H);
  const rx = (xr - xl) / 2, ry = 406 - yt;
  let curls = "";
  for (let i = 0; i <= 8; i++) {                       // round curls over the top of the head
    const angle = Math.PI * (1 + i / 8);
    const x = 660 + (rx - 3) * Math.cos(angle), y = 406 + (ry - 2) * Math.sin(angle);
    curls += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="12"/>`;
  }
  for (const dx of [-25, -12.5, 0, 12.5, 25]) {         // a fringe of small curls
    curls += `<circle cx="${660 + dx}" cy="${389 - Math.abs(dx) * 0.04}" r="7.5"/>`;
  }
  return shortHair(H) + curls;
}

// Hair that is behind the head: long hair on the shoulders, or a bun.
function backHair(look, H) {
  if (look.hair === "long") {
    return `<path d="M${H.x} 396 Q${H.x - 14} 470 ${H.x + 4} 492 L${H.x + 20} 484 L${H.x + 16} 396Z"/>`
      + `<path d="M${H.x2} 396 Q${H.x2 + 14} 470 ${H.x2 - 4} 492 L${H.x2 - 20} 484 L${H.x2 - 16} 396Z"/>`;
  }
  if (look.hair === "bun") {
    // Under a cap the bun sits low at the back, so it does not poke through the cap.
    return look.cap ? `<circle cx="${H.x2 + 3}" cy="438" r="12"/>`
      : `<circle cx="660" cy="${H.y - 20}" r="17"/>`;
  }
  return "";
}

function frontHair(look, H) {
  if (look.hair === "none") return "";
  return look.hair === "curly" ? curlyHair(H) : shortHair(H);
}

// --- extras ---------------------------------------------------------------------------------

function cap(H) {
  const { xl, xr, yt, r } = hairOutline(H);
  const top = yt - 3, round = Math.min(r + 1, 394 - top);    // the sides end above the brows
  return `<g class="ch-cap">`
    + `<path d="M${xl - 1} 394 V${top + round} A${round} ${round} 0 0 1 ${xl - 1 + round} ${top} H${xr + 1 - round} A${round} ${round} 0 0 1 ${xr + 1} ${top + round} V394Z" fill="#D9A441"/>`
    + `<rect x="${xl - 9}" y="388" width="${xr - xl + 18}" height="11" rx="5.5" fill="#A8761F"/>`
    + `<circle cx="660" cy="${top + 5}" r="4" fill="#A8761F"/></g>`;
}

function beard(look, H, uid) {
  return `<g clip-path="url(#ch-head-${uid})" fill="${look.hair_colour}">`
    + `<path d="M${H.x - 2} 414 V${H.y2 + 2} H${H.x2 + 2} V414 Q${H.x2 - 8} 430 676 424 Q660 419 644 424 Q${H.x + 8} 430 ${H.x - 2} 414Z"/></g>`;
}

// --- the outfit -----------------------------------------------------------------------------

function outfitDetail(look) {
  // Lines on the outfit must show on a light and on a dark colour.
  const line = lightness(look.outfit_colour) > 0.45 ? "rgba(27,27,27,0.5)" : CREAM;
  if (look.outfit === "sweater") {
    return `<path d="M642 468 Q660 484 678 468" fill="none" stroke="${INK}" stroke-opacity="0.3" stroke-width="4" stroke-linecap="round"/>`
      + `<path d="M606 572 H714" fill="none" stroke="${INK}" stroke-opacity="0.16" stroke-width="6"/>`;
  }
  if (look.outfit === "shirt") {
    return `<g fill="${CREAM}" stroke="${INK}" stroke-opacity="0.28" stroke-width="1.5" stroke-linejoin="round">`
      + `<polygon points="646,464 660,486 638,490"/><polygon points="674,464 660,486 682,490"/></g>`
      + `<path d="M660 488 V580" stroke="${line}" stroke-opacity="0.5" stroke-width="2"/>`
      + `<circle cx="660" cy="498" r="3" fill="${line}"/>`;
  }
  if (look.outfit === "hoodie") {
    return `<path d="M640 468 Q660 492 680 468" fill="none" stroke="${INK}" stroke-opacity="0.3" stroke-width="5" stroke-linecap="round"/>`
      + `<g fill="none" stroke="${line}" stroke-width="3" stroke-linecap="round"><path d="M650 478 v26"/><path d="M670 478 v26"/></g>`;
  }
  // T-shirt: a round neck.
  return `<path d="M644 467 Q660 480 676 467" fill="none" stroke="${INK}" stroke-opacity="0.3" stroke-width="3.5" stroke-linecap="round"/>`;
}

function arms(look) {
  const tee = look.outfit === "tshirt";
  const sleeve = `fill="none" stroke="${look.outfit_colour}" stroke-width="22" stroke-linecap="round"`;
  const bare = `fill="none" stroke="${look.skin}" stroke-width="18" stroke-linecap="round"`;
  const hand = (x, y) => `<circle cx="${x}" cy="${y}" r="9" fill="${look.skin}"/>`;
  return {
    // Both hands on the keyboard (they are behind the laptop's lid).
    left: `<g class="ch-arm ch-arm-l"><path d="M614 496 Q590 540 624 566" ${sleeve}/>`
      + (tee ? `<path d="M602 534 Q604 556 624 566" ${bare}/>` : "") + hand(626, 568) + "</g>",
    right: `<g class="ch-arm ch-arm-r"><path d="M706 496 Q730 540 696 566" ${sleeve}/>`
      + (tee ? `<path d="M718 534 Q716 556 696 566" ${bare}/>` : "") + hand(694, 568) + "</g>",
    // A finger on the lips (silent mode).
    shh: `<g class="ch-arm-shh"><path d="M706 498 Q724 512 718 530" ${sleeve}/>`
      + `<path d="M718 530 Q704 494 676 466" ${tee ? bare : sleeve.replace('"22"', '"20"')}/>`
      // The hand and the finger have an edge, so they show in front of a face of the same colour.
      + `<circle cx="671" cy="457" r="10" fill="${look.skin}" stroke="${INK}" stroke-opacity="0.4" stroke-width="1.6"/>`
      + `<path d="M669 451 L661 424" fill="none" stroke="${INK}" stroke-opacity="0.4" stroke-width="10.2" stroke-linecap="round"/>`
      + `<path d="M669 451 L661 424" fill="none" stroke="${look.skin}" stroke-width="7" stroke-linecap="round"/>`
      + `<circle cx="670.4" cy="455.6" r="8.6" fill="${look.skin}"/></g>`,
    // Holding up a paper (an answer card).
    hold: `<g class="ch-arm-hold"><path d="M706 498 Q722 518 742 526" ${sleeve}/>`
      + (tee ? `<path d="M722 514 Q732 524 742 526" ${bare}/>` : "") + hand(747, 527) + "</g>",
  };
}

// --- the whole person -----------------------------------------------------------------------

// The SVG of the person as a string. "uid" must differ between two drawings on
// one page (it names the clip of the head).
export function characterSvg(rawLook, { uid = "a", chair = true, laptop = true } = {}) {
  const look = cleanLook(rawLook);
  const H = headBox(look.face);
  const skinDark = lightness(look.skin) < 0.1;
  const rim = skinDark ? "#F2EFE6" : INK;                 // glasses must show on dark skin
  const beardDark = lightness(look.hair_colour) < 0.3;
  const lip = look.beard ? (beardDark ? CREAM : INK) : INK;
  const browColour = look.hair === "none" || lightness(look.hair_colour) > 0.3 ? INK : look.hair_colour;
  const arm = arms(look);
  const hood = look.outfit === "hoodie"
    // The hood is down, lying on the shoulders: so every hair style, the cap and the headset fit.
    ? `<path class="ch-hood" d="M610 500 Q598 444 660 438 Q722 444 710 500Z" fill="${look.outfit_colour}" stroke="${INK}" stroke-opacity="0.25" stroke-width="3"/>`
    : "";
  const eye = (x) => `<circle cx="${x}" cy="414" r="5.5" fill="${CREAM}"/>`;
  const lid = (x) => `<rect class="ch-lid" x="${x - 6.5}" y="407.5" width="13" height="13" rx="3" fill="${look.skin}" style="transform-origin:${x}px 407.5px"/>`;

  return `<g class="ch" data-outfit="${look.outfit}" data-hair="${look.hair}" data-face="${look.face}">`
    + `<defs><clipPath id="ch-head-${uid}"><rect x="${H.x}" y="${H.y}" width="${H.w}" height="${H.h}" rx="${H.r}"/></clipPath></defs>`
    + (chair ? `<rect class="ch-chair" x="584" y="400" width="152" height="180" rx="18" fill="#24565A"/>` : "")
    + hood
    + `<path class="ch-torso" d="M598 580 V500 Q598 468 632 466 H688 Q722 468 722 500 V580Z" fill="${look.outfit_colour}"/>`
    + `<rect class="ch-neck" x="648" y="438" width="24" height="34" fill="${look.skin}"/>`
    + outfitDetail(look)
    + `<g class="ch-head">`
    +   `<g class="ch-hair-back" fill="${look.hair_colour}">${backHair(look, H)}</g>`
    +   `<rect class="ch-face" x="${H.x}" y="${H.y}" width="${H.w}" height="${H.h}" rx="${H.r}" fill="${look.skin}"/>`
    +   (look.beard ? beard(look, H, uid) : "")
    +   `<g class="ch-hair" fill="${look.hair_colour}">${frontHair(look, H)}</g>`
    +   (look.cap ? cap(H) : "")
    +   `<g class="ch-eyes">${eye(647)}${eye(673)}`
    +     `<g class="ch-pupils" fill="${INK}"><circle cx="647.5" cy="414.5" r="2.8"/><circle cx="673.5" cy="414.5" r="2.8"/></g>`
    +     `${lid(647)}${lid(673)}</g>`
    +   `<g class="ch-brows" fill="none" stroke="${browColour}" stroke-width="2.6" stroke-linecap="round">`
    +     `<path class="ch-brow-l" d="M641 403.5 q6 -3 12 0"/><path class="ch-brow-r" d="M667 403.5 q6 -3 12 0"/></g>`
    +   (look.glasses ? `<g class="ch-glasses" fill="none" stroke="${rim}" stroke-width="3"><circle cx="647" cy="414" r="10"/><circle cx="673" cy="414" r="10"/><path d="M657 414 h6"/></g>` : "")
    +   `<g class="ch-mouth">`
    +     `<path class="ch-mouth-smile" d="M649 428 q11 10 22 0Z" fill="${CREAM}" stroke="${lip}" stroke-width="2" stroke-linejoin="round"/>`
    +     `<ellipse class="ch-mouth-talk" cx="660" cy="432" rx="7" ry="5.5" fill="#5E1F16" stroke="${lip}" stroke-width="1.6"/>`
    +     `<path class="ch-mouth-flat" d="M651 432 h18" fill="none" stroke="${lip}" stroke-width="2.6" stroke-linecap="round"/>`
    +     `<path class="ch-mouth-puzzled" d="M651 433 q4.5 -5 9 0 t9 0" fill="none" stroke="${lip}" stroke-width="2.6" stroke-linecap="round"/>`
    +   `</g>`
    +   `<g class="ch-headset">`
    +     `<path d="M${H.x - 2} 414 a${H.w / 2 + 2} ${412 - H.y} 0 0 1 ${H.w + 4} 0" fill="none" stroke="${NAVY}" stroke-width="5"/>`
    +     `<rect x="${H.x - 10}" y="406" width="12" height="24" rx="5" fill="${NAVY}"/><rect x="${H.x2 - 2}" y="406" width="12" height="24" rx="5" fill="${NAVY}"/>`
    +     `<path d="M${H.x - 4} 430 q4 18 24 16" fill="none" stroke="${NAVY}" stroke-width="3" stroke-linecap="round"/>`
    +     `<circle class="ch-mic-glow" cx="${H.x + 21}" cy="446" r="9" fill="#FFE07A"/>`
    +     `<circle class="ch-mic" cx="${H.x + 21}" cy="446" r="4" fill="${NAVY}"/>`
    +   `</g>`
    +   `<g class="ch-what" fill="none" stroke="${CREAM}" stroke-width="4.5" stroke-linecap="round"><path d="M712 372 q0 -11 9 -11 q9 0 9 8.5 q0 6 -7 9.5 q-2.5 1.5 -2.5 6"/><circle cx="720.5" cy="394" r="1.2"/></g>`
    + `</g>`
    + arm.left + arm.right
    + (laptop ? `<g class="ch-laptop"><rect x="604" y="510" width="112" height="70" rx="6" fill="#D9D4C7"/><circle cx="660" cy="544" r="7" fill="#9AA3AF"/></g>` : "")
    + arm.shh + arm.hold
    + `</g>`;
}

// A small drawing of only the person (the Settings preview and the check page).
export function portraitSvg(look, { uid = "p", state = "idle", extra = "" } = {}) {
  return `<svg class="portrait poses ${extra}" data-state="${state}" viewBox="560 322 200 266" role="img" aria-label="The character with the chosen look">`
    + `<rect x="560" y="580" width="200" height="8" fill="#B9773F"/>`
    + characterSvg(look, { uid }) + `</svg>`;
}
