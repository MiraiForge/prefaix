const examples = document.querySelector('.examples');
const replay = document.querySelector('#replay');
const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
let current = document.querySelector('#ask');

function stopReplay() {
  if (!current) return;
  for (const animation of current.getAnimations({ subtree: true })) animation.cancel();
}

// Replay only on request. The transcript stays readable without JS or motion.
if (examples && replay && current) {
  const choices = examples.querySelectorAll('button');

  function updateMotion() {
    stopReplay();
    replay.hidden = motion.matches;
  }
  updateMotion();
  motion.addEventListener('change', updateMotion);
  replay.addEventListener('click', () => {
    stopReplay();
    Array.from(current.children).forEach((line, index) => {
      line.animate([{ opacity: 0 }, { opacity: 1 }], {
        duration: 150, delay: index * 650, fill: 'backwards',
      });
    });
  });

  examples.hidden = false;
  for (const choice of choices) {
    choice.addEventListener('click', () => {
      const targetId = choice.getAttribute('aria-controls');
      const target = targetId ? document.getElementById(targetId) : null;
      if (!target) return;
      stopReplay();
      for (const item of choices) item.setAttribute('aria-pressed', String(item === choice));
      current.setAttribute('aria-hidden', 'true');
      current = target;
      current.removeAttribute('aria-hidden');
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
  button.innerHTML = '<svg aria-hidden="true"><use href="#copy" /></svg><span role="status"></span>';
  const status = button.querySelector('span');
  let timer;
  button.addEventListener('click', async () => {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(code.textContent ?? '');
      status.textContent = 'Copied';
    } catch {
      window.getSelection()?.selectAllChildren(code);
      status.textContent = 'Selected. Copy manually.';
    }
    timer = setTimeout(() => { status.textContent = ''; }, 2400);
  });
  block.append(button);
}

