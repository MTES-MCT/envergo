// Warn the user before leaving the page until the evaluation request is submitted.
(function () {

  var modal = document.getElementById('leave-eval-request-modal');
  var confirmBtn = document.getElementById('leave-eval-request-confirm');
  var pendingUrl = null;

  function preventLeaving(evt) {
    evt.preventDefault();
    evt.returnValue = '';
  }

  function acceptLeaving() {
    window.removeEventListener('beforeunload', preventLeaving);
  }

  // check whether the user is actually about to leave the page
  function isSameTabInternalLink(link, evt) {
    if (evt.defaultPrevented || evt.button !== 0) return false;
    if (evt.metaKey || evt.ctrlKey || evt.shiftKey || evt.altKey) return false;
    if (link.hasAttribute('download')) return false;
    if (link.target && link.target !== '_self') return false;

    var url = new URL(link.href, window.location.href);
    if (url.origin !== window.location.origin) return false;

    // Anchors within the current page do not leave it
    var samePage = url.pathname === window.location.pathname && url.search === window.location.search;
    return !(samePage && url.hash);
  }

  window.addEventListener('beforeunload', preventLeaving);

  document.addEventListener('submit', function (evt) {
    if (evt.target.id === FORM_ID && !evt.defaultPrevented) {
      acceptLeaving();
    }
  });

  document.addEventListener('click', function (evt) {
    var link = evt.target.closest('a[href]');
    if (!link || !isSameTabInternalLink(link, evt)) return;

    evt.preventDefault();
    pendingUrl = link.href;
    window.dsfr(modal).modal.disclose();
  });

  confirmBtn.addEventListener('click', function () {
    if (!pendingUrl) return;
    acceptLeaving();
    window.location.href = pendingUrl;
  });

})();
