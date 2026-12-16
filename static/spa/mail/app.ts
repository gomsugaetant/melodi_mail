// @ts-nocheck
import { createApp } from '/static/base/melodiJS/index.js';
import { router } from './router.js';
import { store } from './store.js';

function iconUrl(name, fill = '#475569') {
  if (typeof window._url === 'function') {
    const u = window._url('static_base_icons', { name, fill });
    if (u) return u;
  }
  return `/static_base_icons?name=${encodeURIComponent(name)}&fill=${encodeURIComponent(fill)}`;
}

function startMailApp() {
  const mountEl = document.getElementById('melodi-mail-app');
  if (!mountEl) return;

  const app = createApp({
    delimiters: ['[[', ']]'],
    data() {
      return {
        currentHash: window.location.hash.replace(/^#\/?/, '') || 'accounts',
      };
    },
    methods: {
      navTo(route) {
        this.currentHash = route;
        window.location.hash = `#/${route}`;
      },
      icon(name, fill = '#475569') {
        return iconUrl(name, fill);
      },
    },
    mounted() {
      const updateHash = () => {
        this.currentHash = window.location.hash.replace(/^#\/?/, '') || 'accounts';
      };
      window.addEventListener('hashchange', updateHash);
      updateHash();
      this.$store.dispatch('fetchAll');
    },
    template: `
      <div class="melodi-mail-spa-root">
        <div class="d-flex flex-wrap justify-content-between align-items-center gap-3 mb-4">
          <div>
            <h2 class="h4 fw-bold mb-1" style="color: var(--ds-color-text, #0f172a);">
              Messagerie & Serveurs SMTP
            </h2>
            <p class="text-muted small mb-0">
              Configurez vos comptes SMTP multi-serveurs, le fournisseur d'envoi, testez et suivez vos e-mails.
            </p>
          </div>
        </div>

        <div v-if="$store.state.successMessage" class="ds-alert ds-alert-success mb-3 d-flex justify-content-between align-items-center">
          <span>[[ $store.state.successMessage ]]</span>
          <button type="button" class="btn-close" @click="$store.commit('SET_SUCCESS_MESSAGE', null)"></button>
        </div>
        <div v-if="$store.state.error" class="ds-alert ds-alert-danger mb-3 d-flex justify-content-between align-items-center">
          <span>[[ $store.state.error ]]</span>
          <button type="button" class="btn-close" @click="$store.commit('SET_ERROR', null)"></button>
        </div>

        <div class="row g-4">
          <div class="col-xl-3 col-lg-4">
            <div class="ds-card p-3 shadow-sm">
              <div class="d-flex flex-column gap-1">
                <a href="#/accounts" class="ds-sidebar-item" :class="{ active: currentHash === 'accounts' }" @click="navTo('accounts')">
                  <img :src="icon('dns', '#475569')" class="nav-icon" alt="" />
                  <span>Comptes SMTP</span>
                </a>
                <a href="#/config" class="ds-sidebar-item" :class="{ active: currentHash === 'config' }" @click="navTo('config')">
                  <img :src="icon('tune', '#475569')" class="nav-icon" alt="" />
                  <span>Configuration Globale</span>
                </a>
                <a href="#/send" class="ds-sidebar-item" :class="{ active: currentHash === 'send' }" @click="navTo('send')">
                  <img :src="icon('send', '#475569')" class="nav-icon" alt="" />
                  <span>Envoyer / Tester</span>
                </a>
                <a href="#/logs" class="ds-sidebar-item" :class="{ active: currentHash === 'logs' }" @click="navTo('logs')">
                  <img :src="icon('history', '#475569')" class="nav-icon" alt="" />
                  <span>Journal des Envois</span>
                </a>
              </div>
            </div>
          </div>

          <div class="col-xl-9 col-lg-8">
            <router-view></router-view>
          </div>
        </div>
      </div>
    `,
  });

  app.use(router);
  app.use(store);
  app.mount(mountEl);
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', startMailApp);
} else {
  setTimeout(startMailApp, 0);
}
