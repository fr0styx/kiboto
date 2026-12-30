/**
 * Security: the list of people on the sign-in page (D10). Off by default: anyone who can open the
 * sign-in page then sees every account's name. It could only be turned on in a file before.
 */
import { api } from '../../api.js';
import { showToast } from '../../toast.js';
import { t } from '../../i18n.js';
import { cardTrouble } from './card-state.js';

export async function renderLoginChooser() {
  // a sign-in rule: on Security › Sign-in rules, after the two-step rule (setcv-e)
  const page = document.getElementById('sec-signin');
  const anchor = document.getElementById('sec-outside-checks') || document.getElementById('sec-advisor-card');
  if (!page && !anchor) return false;
  let box = document.getElementById('sec-login-chooser');
  if (!box) {
    box = document.createElement('div');
    box.id = 'sec-login-chooser';
    box.className = 'sec-advisor-card';
    if (page) page.append(box);
    else anchor?.after(box);
  }
  let view;
  try {
    view = await api.get('/api/security/login-chooser');
  } catch (err) {
    cardTrouble(box, err, renderLoginChooser, t('lgc.label', 'Show the people on the sign-in page'));
    return false;
  }
  box.hidden = false;
  const input = Object.assign(document.createElement('input'), {
    type: 'checkbox',
    className: 'sth-switch',
    checked: !!view?.on,
  });
  input.setAttribute('role', 'switch');
  input.dataset.loginChooser = '1';
  const strong = Object.assign(document.createElement('strong'), {
    textContent: t('lgc.label', 'Show the people on the sign-in page'),
  });
  const note = Object.assign(document.createElement('span'), {
    className: 'immich-note',
    textContent: t(
      'lgc.desc',
      'Each person then picks their name instead of typing it. Anyone who can open the sign-in page sees every name, so leave it off when this Kiboto can be reached from outside your home.'
    ),
  });
  const words = Object.assign(document.createElement('span'), { className: 'sec-oc-words' });
  words.append(strong, note);
  const label = Object.assign(document.createElement('label'), { className: 'sec-oc-row' });
  label.append(input, words);
  box.replaceChildren(label);
  input.addEventListener('change', async () => {
    try {
      await api.put('/api/security/login-chooser', { on: input.checked });
      showToast(
        input.checked
          ? t('lgc.on', 'The sign-in page shows the people now.')
          : t('lgc.off', 'The sign-in page no longer shows the people.'),
        'success'
      );
    } catch (err) {
      input.checked = !input.checked;
      showToast(t('sec.oc_failed', "Couldn't change it: {error}", { error: err?.message || '' }), 'error');
    }
  });
  return true;
}
