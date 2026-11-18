// The in-page confirm dialog (a <dialog>): createConfirm(getEls) -> confirm({title, message, confirmLabel, cancelLabel}) -> Promise<boolean>.
// getEls() returns {dialog, title, message, yes, no}. A second call while the dialog is open answers false at once, so a
// double tap on a Delete button produces one dialog and one request. Text goes in with textContent only.
export function createConfirm(getEls) {
  return function confirm({ title = 'Are you sure?', message = '', confirmLabel = 'OK', cancelLabel = 'Cancel' } = {}) {
    const { dialog, title: titleEl, message: messageEl, yes, no } = getEls();
    if (dialog.open) return Promise.resolve(false);
    return new Promise((resolve) => {
      titleEl.textContent = title;
      messageEl.textContent = message;
      yes.textContent = confirmLabel;
      no.textContent = cancelLabel;
      let answer = false;
      const finish = () => {
        yes.removeEventListener('click', onYes);
        no.removeEventListener('click', onNo);
        dialog.removeEventListener('close', finish);
        resolve(answer);
      };
      const onYes = () => { answer = true; dialog.close(); };
      const onNo = () => { answer = false; dialog.close(); };
      yes.addEventListener('click', onYes);
      no.addEventListener('click', onNo);
      dialog.addEventListener('close', finish);
      try {
        dialog.showModal();
      } catch (err) {
        finish();                                    // answer false; the listeners are removed and the guard is released
        return;
      }
      no.focus();
    });
  };
}
