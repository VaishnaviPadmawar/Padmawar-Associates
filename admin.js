const loginPanel = document.getElementById('loginPanel');
const loginForm = document.getElementById('loginForm');
const loginFeedback = document.getElementById('loginFeedback');
const dashboard = document.getElementById('dashboard');
const dashboardFeedback = document.getElementById('dashboardFeedback');
const leadList = document.getElementById('leadList');
const refreshButton = document.getElementById('refreshButton');
const logoutButton = document.getElementById('logoutButton');

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: {
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...options.headers,
    },
  });
  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.error || 'The request could not be completed.');
  }
  return result;
}

function showDashboard() {
  loginPanel.hidden = true;
  dashboard.hidden = false;
}

function showLogin() {
  dashboard.hidden = true;
  loginPanel.hidden = false;
}

function makeLeadCard(lead) {
  const card = document.createElement('article');
  card.className = 'lead-card';

  const topline = document.createElement('div');
  topline.className = 'lead-topline';
  const identity = document.createElement('div');
  const name = document.createElement('h2');
  name.className = 'lead-name';
  name.textContent = lead.name;
  const email = document.createElement('a');
  email.className = 'lead-email';
  email.href = `mailto:${lead.email}`;
  email.textContent = lead.email;
  const date = document.createElement('time');
  date.className = 'lead-date';
  date.dateTime = lead.created_at;
  date.dataset.noTranslate = 'true';
  date.textContent = new Date(lead.created_at).toLocaleString(window.getSiteLanguage() === 'mr' ? 'mr-IN' : 'en-IN');
  identity.append(name, email, date);
  topline.append(identity);

  const message = document.createElement('p');
  message.className = 'lead-message';
  message.dataset.noTranslate = 'true';
  message.textContent = lead.message;

  const controls = document.createElement('div');
  controls.className = 'lead-controls';
  const label = document.createElement('label');
  label.textContent = 'Enquiry status';
  const status = document.createElement('select');
  status.setAttribute('aria-label', 'Enquiry status');
  for (const value of ['new', 'contacted', 'closed']) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = value.charAt(0).toUpperCase() + value.slice(1);
    option.selected = value === lead.status;
    status.append(option);
  }
  status.addEventListener('change', async () => {
    status.disabled = true;
    dashboardFeedback.textContent = '';
    try {
      await requestJson(`/api/admin/leads/${lead.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ status: status.value }),
      });
      lead.status = status.value;
      window.setSiteText(dashboardFeedback, 'Enquiry status updated.');
      dashboardFeedback.classList.add('is-success');
    } catch (error) {
      status.value = lead.status;
      window.setSiteText(dashboardFeedback, error.message);
      dashboardFeedback.classList.remove('is-success');
    } finally {
      status.disabled = false;
    }
  });
  label.append(status);
  controls.append(label);

  name.dataset.noTranslate = 'true';
  email.dataset.noTranslate = 'true';
  card.append(topline, message, controls);
  return card;
}

async function loadLeads() {
  dashboardFeedback.textContent = '';
  dashboardFeedback.classList.remove('is-success');
  leadList.replaceChildren();
  const loading = document.createElement('p');
  loading.className = 'empty-state';
  loading.textContent = 'Loading enquiries…';
  leadList.append(loading);
  window.applySiteLanguage();

  try {
    const result = await requestJson('/api/admin/leads');
    if (result.leads.length === 0) {
      const empty = document.createElement('p');
      empty.className = 'empty-state';
      empty.textContent = 'No enquiries yet. New website submissions will appear here.';
      leadList.replaceChildren(empty);
      window.applySiteLanguage();
      return;
    }
    leadList.replaceChildren(...result.leads.map(makeLeadCard));
    window.applySiteLanguage();
  } catch (error) {
    if (error.message.includes('sign in') || error.message.includes('session expired')) {
      showLogin();
    }
    window.setSiteText(dashboardFeedback, error.message);
    dashboardFeedback.classList.remove('is-success');
  }
}

loginForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const submitButton = loginForm.querySelector('button[type="submit"]');
  const password = new FormData(loginForm).get('password');
  loginFeedback.textContent = '';
  loginFeedback.classList.remove('is-success');
  submitButton.disabled = true;
  try {
    await requestJson('/api/admin/login', {
      method: 'POST',
      body: JSON.stringify({ password }),
    });
    loginForm.reset();
    showDashboard();
    await loadLeads();
  } catch (error) {
    window.setSiteText(loginFeedback, error.message);
  } finally {
    submitButton.disabled = false;
  }
});

refreshButton.addEventListener('click', loadLeads);

logoutButton.addEventListener('click', async () => {
  logoutButton.disabled = true;
  try {
    await requestJson('/api/admin/logout', { method: 'POST', body: '{}' });
    showLogin();
    window.setSiteText(loginFeedback, 'You have signed out.');
    loginFeedback.classList.add('is-success');
  } catch (error) {
    window.setSiteText(dashboardFeedback, error.message);
    dashboardFeedback.classList.remove('is-success');
  } finally {
    logoutButton.disabled = false;
  }
});

requestJson('/api/admin/session')
  .then(({ authenticated }) => {
    if (authenticated) {
      showDashboard();
      return loadLeads();
    }
    showLogin();
  })
  .catch((error) => {
    showLogin();
    window.setSiteText(loginFeedback, error.message);
  });

window.addEventListener('site-language-changed', () => {
  document.querySelectorAll('.lead-date').forEach((date) => {
    date.textContent = new Date(date.dateTime).toLocaleString(window.getSiteLanguage() === 'mr' ? 'mr-IN' : 'en-IN');
  });
});
