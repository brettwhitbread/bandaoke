(() => {
  'use strict';
  const frame = document.getElementById('directPreview');
  const box = document.getElementById('directPreviewBox');

  function fitPreview() {
    const queue = frame.getAttribute('src') === window.bandaokeDisplayPages?.Queue;
    if (!queue) {
      frame.style.width = '';
      frame.style.height = '';
      frame.style.transform = '';
      return;
    }
    const width = box.clientWidth;
    const height = box.clientHeight;
    if (!width || !height) return;

    // Give Queue Display a full-size viewport, preserving its display layout.
    const scale = Math.min(width / 1280, height / 720);
    frame.style.width = `${width / scale}px`;
    frame.style.height = `${height / scale}px`;
    frame.style.transform = `scale(${scale})`;
  }

  new ResizeObserver(fitPreview).observe(box);
  new MutationObserver(fitPreview).observe(frame, {attributes: true, attributeFilter: ['src']});
  fitPreview();
})();
