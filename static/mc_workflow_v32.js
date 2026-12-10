(() => {
 const label = /\bnext singer\b|^on stage$/i;
 function tagButtons() {
  for (const control of document.querySelectorAll('button, input[type=button], input[type=submit], [role=button], a.button')) {
   const text = [control.textContent, control.value, control.title, control.getAttribute('aria-label')];
   const prompt = text.some(value => label.test((value || '').trim()));
   control.classList.toggle('call-singer', prompt);
  }
 }
 new MutationObserver(tagButtons).observe(document.body, {childList:true,subtree:true,characterData:true});
 tagButtons();
})();
