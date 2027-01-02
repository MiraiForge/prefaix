const examples = document.querySelector('.examples');
const replay = document.querySelector('#replay');
const screen = document.querySelector('.screen');
const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
let current = document.querySelector('#ask');

// The demo performs on a copy. The real transcript stays in the page untouched for screen readers, and without JS or
// motion it is simply there to read.
let stage;
let timer;

function stopDemo() {
  clearTimeout(timer);
  stage?.remove();
  stage = undefined;
  current?.classList.remove('playing');
}

// Hides a line's text in place, so nothing moves as it returns piece by piece. Gives one function per piece.
function conceal(line, pattern, caret) {
  const nodes = [];
  const walker = document.createTreeWalker(line, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) nodes.push(walker.currentNode);
  return nodes.flatMap((node, index) => {
    const pieces = node.data.match(pattern) ?? [];
    const rest = document.createElement('span');
    rest.className = 'unseen';
    rest.textContent = node.data;
    node.data = '';
    node.after(rest);
    if (caret && index === 0) rest.before(caret);
    return pieces.map((piece) => () => {
      node.data += piece;
      rest.textContent = rest.textContent.slice(piece.length);
      if (caret) rest.before(caret);
    });
  });
}

// Sets the stage for the current example. Returns its steps, each with the wait before it in milliseconds.
function prepareDemo() {
  stopDemo();
  stage = current.cloneNode(true);
  stage.removeAttribute('id');
  stage.setAttribute('aria-hidden', 'true');
  stage.classList.add('stage');
  const steps = [];
  const step = (wait, run) => steps.push([wait, run]);

  Array.from(stage.children).forEach((line, index) => {
    const show = () => { line.classList.remove('unseen'); };
    if (index > 0) line.classList.add('unseen');

    if ('agent' in line.dataset) {
      const spinner = document.createElement('span');
      spinner.className = 'spinner';
      step(0, () => line.append(spinner));
      for (const glyph of '⠋⠙⠹⠸⠼⠴⠦⠧') step(80, () => { spinner.textContent = `${glyph} working…`; });
      step(80, () => { spinner.remove(); show(); });
      // Answers stream in. A drafted command lands on the input line in one go.
      if (line.matches('samp')) for (const reveal of conceal(line, /\S+\s*|\s+/g)) step(42, reveal);
      else line.classList.add('arrive');
    } else if (line.matches('samp')) {
      step(100, show);
    } else if (line.matches('.note')) {
      line.classList.add('arrive');
      step(350, show);
    } else if (line.querySelector('.cursor')) {
      step(250, show);
    } else {
      const caret = document.createElement('span');
      caret.className = 'caret';
      const keys = conceal(line, /./gsu, caret);
      step(index > 0 ? 250 : 0, show);
      keys.forEach((press, key) => step(key > 0 ? 16 + (key * 7) % 14 : index > 0 ? 200 : 450, press));
      step(200, () => caret.remove());
    }
  });
  step(100, stopDemo);

  current.classList.add('playing');
  screen.append(stage);
  return steps;
}

function runDemo([next, ...rest]) {
  if (!next) return;
  timer = setTimeout(() => { next[1](); runDemo(rest); }, next[0]);
}

if (examples && replay && screen && current) {
  const choices = examples.querySelectorAll('button');
  // One performance, as soon as any of the terminal is in view: a waiting stage would look like an empty terminal.
  const firstView = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) return;
    firstView.disconnect();
    runDemo(opening);
  });
  let opening = [];

  function playDemo() {
    firstView.disconnect();
    if (!motion.matches) runDemo(prepareDemo());
  }
  function updateMotion() {
    firstView.disconnect();
    stopDemo();
    replay.hidden = motion.matches;
  }
  updateMotion();
  motion.addEventListener('change', updateMotion);
  replay.addEventListener('click', playDemo);
  if (!motion.matches) {
    opening = prepareDemo();
    firstView.observe(screen);
  }

  examples.hidden = false;
  for (const choice of choices) {
    choice.addEventListener('click', () => {
      const targetId = choice.getAttribute('aria-controls');
      const target = targetId ? document.getElementById(targetId) : null;
      if (!target || target === current) return;
      const previous = examples.querySelector('[aria-pressed=true]');
      stopDemo();
      for (const item of choices) item.setAttribute('aria-pressed', String(item === choice));
      current.setAttribute('aria-hidden', 'true');
      current = target;
      current.removeAttribute('aria-hidden');
      // The marker over the new choice starts where the old one was. Browsers that can't animate a pseudo-element would
      // move the whole button instead, so they skip it.
      if (previous && !motion.matches && 'pseudoElement' in KeyframeEffect.prototype) {
        const shift = previous.offsetLeft - choice.offsetLeft;
        const stretch = previous.offsetWidth / choice.offsetWidth;
        choice.animate([{ transform: `translateX(${shift}px) scaleX(${stretch})` }, { transform: 'none' }], {
          duration: 280, easing: 'cubic-bezier(.77, 0, .175, 1)', pseudoElement: '::before',
        });
      }
      playDemo();
    });
  }
}

for (const block of document.querySelectorAll('pre')) {
  const code = block.querySelector('code');
  if (!code) continue;
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'copy';
  button.setAttribute('aria-label', 'Copy commands');
  button.title = 'Copy commands';
  button.innerHTML = '<svg aria-hidden="true"><use href="#copy" /></svg><svg aria-hidden="true"><use href="#check" /></svg><span role="status"></span>';
  const status = button.querySelector('span');
  let reset;
  button.addEventListener('click', async () => {
    clearTimeout(reset);
    try {
      await navigator.clipboard.writeText(code.textContent ?? '');
      status.textContent = 'Copied';
      button.classList.add('copied');
    } catch {
      window.getSelection()?.selectAllChildren(code);
      status.textContent = 'Selected. Copy manually.';
    }
    reset = setTimeout(() => { status.textContent = ''; button.classList.remove('copied'); }, 2400);
  });
  block.append(button);
}

