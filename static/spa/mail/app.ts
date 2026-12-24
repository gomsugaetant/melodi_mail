// @ts-nocheck
import { createApp } from '/static/base/melodiJS/index.js';
import { router } from './router.js';
import { store } from './store.js';

function iconUrl(name, fill = '#475569') {
  if (typeof window._url === 'function') {
    try {
      const u = window._url('icons', { name, fill });
      if (u) return u;
    } catch (e) {
      // Fallback vers l'URL directe si le scope n'est pas enregistré
    }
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
    computed: {
      activeSmtpCount() {
        return (this.$store.state.smtpAccounts || []).filter((a) => a.is_active).length;
      },
      totalSmtpCount() {
        return (this.$store.state.smtpAccounts || []).length;
      },
      strategyProvidersCount() {
        return (this.$store.state.configuredProviders || []).length;
      },
      monthlyQuotaStats() {
        const list = this.$store.state.smtpAccounts || [];
        const sent = list.reduce((sum, a) => sum + Number(a.sent_this_month || 0), 0);
        const max = list.reduce((sum, a) => sum + Number(a.max_per_month || 0), 0);
        const pct = max > 0 ? Math.min(100, Math.round((sent / max) * 100)) : 0;
        return { sent, max, pct };
      },
      logsSummary() {
        const logs = this.$store.state.logs || [];
        const sent = logs.filter((l) => l.status === 'sent').length;
        const failed = logs.filter((l) => l.status === 'failed').length;
        const queued = logs.filter((l) => l.status === 'queued' || l.status === 'retrying' || l.status === 'sending').length;
        return { total: logs.length, sent, failed, queued };
      },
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
        <!-- En-tête -->
        <div class="mail-hero">
          <div class="mail-hero-title-group">
            <div class="mail-hero-icon" aria-hidden="true">
              <img :src="icon('mail', '#0f294a')" alt="" />
            </div>
            <div>
              <h1 class="mail-hero-title">Messagerie & Serveurs SMTP</h1>
              <p class="mail-hero-subtitle">
                Configurez vos serveurs SMTP, orchestrez la stratégie multi-providers et suivez la file d'envoi.
              </p>
            </div>
          </div>
          <div class="d-flex flex-wrap gap-2">
            <button type="button" class="ds-btn ds-btn-outline-secondary ds-btn-sm" @click="$store.dispatch('fetchAll')">
              Actualiser
            </button>
            <button type="button" class="ds-btn ds-btn-primary ds-btn-sm" @click="navTo('send')">
              Envoyer un test
            </button>
          </div>
        </div>

        <!-- KPIs synthétiques -->
        <div class="row g-3 mb-3">
          <div class="col-6 col-lg-3">
            <div class="mail-kpi-card">
              <div class="mail-kpi-icon kpi-primary" aria-hidden="true">
                <img :src="icon('dns', '#2563eb')" alt="" />
              </div>
              <div class="mail-kpi-body">
                <div class="mail-kpi-label">Comptes SMTP</div>
                <div class="mail-kpi-value">[[ activeSmtpCount ]] / [[ totalSmtpCount ]]</div>
                <div class="mail-kpi-sub">actifs</div>
              </div>
            </div>
          </div>
          <div class="col-6 col-lg-3">
            <div class="mail-kpi-card">
              <div class="mail-kpi-icon kpi-info" aria-hidden="true">
                <img :src="icon('swap_vert', '#0891b2')" alt="" />
              </div>
              <div class="mail-kpi-body">
                <div class="mail-kpi-label">Stratégie</div>
                <div class="mail-kpi-value">[[ strategyProvidersCount ]]</div>
                <div class="mail-kpi-sub">provider(s) actifs</div>
              </div>
            </div>
          </div>
          <div class="col-6 col-lg-3">
            <div class="mail-kpi-card">
              <div class="mail-kpi-icon kpi-warning" aria-hidden="true">
                <img :src="icon('speed', '#d97706')" alt="" />
              </div>
              <div class="mail-kpi-body">
                <div class="mail-kpi-label">Quota mensuel</div>
                <div class="mail-kpi-value">[[ monthlyQuotaStats.sent ]] / [[ monthlyQuotaStats.max ]]</div>
                <div class="mail-kpi-sub">[[ monthlyQuotaStats.pct ]]% consommé</div>
              </div>
            </div>
          </div>
          <div class="col-6 col-lg-3">
            <div class="mail-kpi-card">
              <div class="mail-kpi-icon kpi-success" aria-hidden="true">
                <img :src="icon('history', '#16a34a')" alt="" />
              </div>
              <div class="mail-kpi-body">
                <div class="mail-kpi-label">Journal récent</div>
                <div class="mail-kpi-value">[[ logsSummary.sent ]]</div>
                <div class="mail-kpi-sub">
                  envoyé(s)<span v-if="logsSummary.failed"> · [[ logsSummary.failed ]] échec(s)</span><span v-if="logsSummary.queued"> · [[ logsSummary.queued ]] en file</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Alertes globales -->
        <div v-if="$store.state.successMessage" class="ds-alert ds-alert-success mb-3 d-flex justify-content-between align-items-center">
          <span>[[ $store.state.successMessage ]]</span>
          <button type="button" class="btn-close" aria-label="Fermer" @click="$store.commit('SET_SUCCESS_MESSAGE', null)"></button>
        </div>
        <div v-if="$store.state.error" class="ds-alert ds-alert-danger mb-3 d-flex justify-content-between align-items-center">
          <span>[[ $store.state.error ]]</span>
          <button type="button" class="btn-close" aria-label="Fermer" @click="$store.commit('SET_ERROR', null)"></button>
        </div>

        <!-- Navigation horizontale pleine largeur -->
        <nav class="mail-nav-shell" aria-label="Navigation Messagerie SMTP">
          <div class="mail-nav-list">
            <a href="#/accounts" class="mail-nav-link" :class="{ active: currentHash === 'accounts' }" :aria-current="currentHash === 'accounts' ? 'page' : null" @click="navTo('accounts')">
              <img :src="icon('dns', currentHash === 'accounts' ? '#0f294a' : '#64748b')" class="mail-nav-icon" alt="" />
              <span>Comptes SMTP</span>
              <span class="mail-nav-badge">[[ totalSmtpCount ]]</span>
            </a>
            <a href="#/strategy" class="mail-nav-link" :class="{ active: currentHash === 'strategy' }" :aria-current="currentHash === 'strategy' ? 'page' : null" @click="navTo('strategy')">
              <img :src="icon('swap_vert', currentHash === 'strategy' ? '#0f294a' : '#64748b')" class="mail-nav-icon" alt="" />
              <span>Stratégie & Providers</span>
              <span class="mail-nav-badge">[[ strategyProvidersCount ]]</span>
            </a>
            <a href="#/config" class="mail-nav-link" :class="{ active: currentHash === 'config' }" :aria-current="currentHash === 'config' ? 'page' : null" @click="navTo('config')">
              <img :src="icon('tune', currentHash === 'config' ? '#0f294a' : '#64748b')" class="mail-nav-icon" alt="" />
              <span>Paramètres SMTP</span>
            </a>
            <a href="#/send" class="mail-nav-link" :class="{ active: currentHash === 'send' }" :aria-current="currentHash === 'send' ? 'page' : null" @click="navTo('send')">
              <img :src="icon('send', currentHash === 'send' ? '#0f294a' : '#64748b')" class="mail-nav-icon" alt="" />
              <span>Envoyer / Tester</span>
            </a>
            <a href="#/logs" class="mail-nav-link" :class="{ active: currentHash === 'logs' }" :aria-current="currentHash === 'logs' ? 'page' : null" @click="navTo('logs')">
              <img :src="icon('history', currentHash === 'logs' ? '#0f294a' : '#64748b')" class="mail-nav-icon" alt="" />
              <span>Journal des Envois</span>
              <span class="mail-nav-badge">[[ logsSummary.total ]]</span>
            </a>
          </div>
        </nav>

        <!-- Vue active (pleine largeur) -->
        <div class="mail-main-content">
          <router-view></router-view>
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
