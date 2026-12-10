(() => {
 const label = /^(?:next singer(?: on stage)?|on stage)$/i;
 function tagButtons() {
  for (const button of document.querySelectorAll('button')) {
   if (label.test(button.textContent.trim())) button.classList.add('call-singer');
  }
 }
 new MutationObserver(tagButtons).observe(document.body, {childList:true,subtree:true,characterData:true});
 tagButtons();
})();
