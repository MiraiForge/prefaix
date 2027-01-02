// Brings the pixel landscape to life. Everything is drawn at the artwork's own size, so lights stay on its grid.
// The CSS background is the same picture: without JS or motion, the scene is simply still.
const valley = document.querySelector('.valley');
const scenery = document.querySelector('#scenery');
const still = window.matchMedia('(prefers-reduced-motion: reduce)');
const PAUSED = 'prefaix-scenery-paused';

const CROSSES = [[231, 27], [158, 38], [572, 41], [656, 57], [611, 72], [93, 73], [25, 94], [697, 131], [567, 135], [86, 142], [153, 149]];
const STARS = [[592, 15], [425, 18], [196, 22], [327, 28], [45, 39], [32, 42], [30, 75], [648, 78], [681, 87], [663, 95]];
const FIREFLIES = [
  [81, 266], [117, 271], [159, 279], [74, 292], [24, 309], [147, 311], [116, 312], [41, 315], [60, 320], [45, 334], [23, 338], [63, 345],
  [688, 262], [553, 264], [632, 267], [617, 270], [636, 270], [630, 271], [581, 273], [630, 278], [640, 280], [553, 284],
  [628, 298], [626, 302], [662, 306], [706, 306], [559, 326], [636, 333], [580, 339], [664, 342],
];
const TAIL = 27;
// The meteor painted in the artwork has its head at 72, 115 and falls one pixel for every two across.
const meteorY = (x) => 115 - Math.floor((x - 72) / 2);

function animateValley(image) {
  const canvas = document.createElement('canvas');
  const sky = document.createElement('canvas');
  canvas.width = sky.width = image.naturalWidth;
  canvas.height = sky.height = image.naturalHeight;
  const ctx = canvas.getContext('2d');
  const base = sky.getContext('2d');
  if (!ctx || !base) return;
  base.drawImage(image, 0, 0);

  const toggle = scenery.querySelector('button');
  let visible = false;
  let paused = false;
  // Storage can be blocked. The choice then lasts for this visit.
  try { paused = localStorage.getItem(PAUSED) === 'true'; } catch {}
  let timer = 0;
  let frame = 0;
  let flight;
  let painted = true;
  let nextFlight = 7000;
  // The scene's own clock, in milliseconds. It stands still while nothing is drawn, so a pause resumes where it stopped.
  let clock = 0;
  let drawn = 0;

  // A light dims by blending the artwork right beside it over the top.
  function cover(x, y, from, alpha, width = 1, height = 1) {
    ctx.globalAlpha = alpha;
    ctx.drawImage(sky, x + from, y, width, height, x, y, width, height);
  }
  // 0 to 1 in four visible steps, each light on its own slow rhythm.
  function pulse(seconds, index, period) {
    const wave = Math.sin((seconds / (period + (index * 1.7) % 4)) * Math.PI * 2 + index * 2.4);
    return Math.round((wave * .5 + .5) * 4) / 4;
  }

  function drawMeteor(now) {
    if (!flight && now >= nextFlight) {
      // The first flight sets the painted meteor free from where it hangs.
      const first = painted;
      if (first) {
        for (let x = 72; x < 72 + TAIL + 2; x++) {
          for (const y of [meteorY(x) - 1, meteorY(x), meteorY(x) + 1]) base.drawImage(image, x + 30, y, 1, 1, x, y, 1, 1);
        }
        painted = false;
      }
      flight = { start: now, from: first ? 72 : 130, first };
    }
    if (!flight) return;
    const travelled = Math.round((now - flight.start) * .1);
    const head = flight.from - travelled;
    const arriving = flight.first ? 1 : Math.min(1, travelled / 24);
    const leaving = Math.min(1, Math.max(0, (head - 28) / 30));
    ctx.fillStyle = '#a6cbc0';
    for (let i = 0; i < TAIL; i++) {
      ctx.globalAlpha = (1 - i / TAIL) * arriving * leaving;
      ctx.fillRect(head + i, meteorY(head + i), 1, 1);
    }
    if (head <= 28) {
      flight = undefined;
      nextFlight = now + 40000 + Math.random() * 30000;
    }
  }

  function draw() {
    const now = performance.now();
    clock += Math.min(now - drawn, 200);
    drawn = now;
    const seconds = clock / 1000;
    ctx.globalAlpha = 1;
    ctx.drawImage(sky, 0, 0);
    CROSSES.forEach(([x, y], i) => {
      const dim = pulse(seconds, i, 5) * .8;
      cover(x - 1, y - 2, 5, dim, 3, 5);
      cover(x, y, 0, dim * .6);
    });
    STARS.forEach(([x, y], i) => cover(x, y, 3, pulse(seconds, i, 4) * .8));
    FIREFLIES.forEach(([x, y], i) => {
      const glow = pulse(seconds, i, 3.5);
      cover(x, y, -2, (1 - glow) * .85);
      ctx.globalAlpha = glow * .11;
      ctx.fillStyle = '#ffd289';
      ctx.fillRect(x - 1, y, 3, 1);
      ctx.fillRect(x, y - 1, 1, 3);
    });
    // Lamplight in the lookout, and the beacon on its mast.
    const flicker = Math.sin(seconds * 1.3) * Math.sin(seconds * 2.9) * Math.sin(seconds * .7);
    ctx.globalAlpha = Math.round((flicker * .5 + .5) * 4) * .045;
    ctx.fillStyle = '#0a1115';
    ctx.fillRect(54, 191, 40, 11);
    cover(91, 157, 2, 1 - pulse(seconds, 0, 3));
    drawMeteor(clock);
    schedule();
  }

  function schedule() {
    timer = window.setTimeout(() => { frame = requestAnimationFrame(draw); }, flight ? 16 : 110);
  }
  function update() {
    clearTimeout(timer);
    cancelAnimationFrame(frame);
    scenery.hidden = still.matches;
    toggle.textContent = paused ? 'Play scenery' : 'Pause scenery';
    if (still.matches) canvas.remove();
    else {
      if (!canvas.isConnected) {
        ctx.globalAlpha = 1;
        ctx.drawImage(sky, 0, 0);
        valley.append(canvas);
      }
      if (visible && !paused) schedule();
    }
  }

  new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; update(); }).observe(valley);
  still.addEventListener('change', update);
  toggle.addEventListener('click', () => {
    paused = !paused;
    try { localStorage.setItem(PAUSED, String(paused)); } catch {}
    update();
  });
}

if (valley && scenery) {
  const image = new Image();
  image.addEventListener('load', () => animateValley(image));
  image.src = 'valley.png';
}
