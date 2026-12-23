import{createApp as o}from"/static/base/melodiJS/index.js";import{router as d}from"./router.js";import{store as u}from"./store.js";function v(e,t="#475569"){if(typeof window._url=="function"){const s=window._url("static_base_icons",{name:e,fill:t});if(s)return s}return`/static_base_icons?name=${encodeURIComponent(e)}&fill=${encodeURIComponent(t)}`}function r(){const e=document.getElementById("melodi-mail-app");if(!e)return;const t=o({delimiters:["[[","]]"],data(){return{currentHash:window.location.hash.replace(/^#\/?/,"")||"accounts"}},computed:{activeSmtpCount(){return(this.$store.state.smtpAccounts||[]).filter(s=>s.is_active).length},totalSmtpCount(){return(this.$store.state.smtpAccounts||[]).length},strategyProvidersCount(){return(this.$store.state.configuredProviders||[]).length},monthlyQuotaStats(){const s=this.$store.state.smtpAccounts||[],i=s.reduce((a,c)=>a+Number(c.sent_this_month||0),0),n=s.reduce((a,c)=>a+Number(c.max_per_month||0),0),l=n>0?Math.min(100,Math.round(i/n*100)):0;return{sent:i,max:n,pct:l}},logsSummary(){const s=this.$store.state.logs||[],i=s.filter(a=>a.status==="sent").length,n=s.filter(a=>a.status==="failed").length,l=s.filter(a=>a.status==="queued"||a.status==="retrying"||a.status==="sending").length;return{total:s.length,sent:i,failed:n,queued:l}}},methods:{navTo(s){this.currentHash=s,window.location.hash=`#/${s}`},icon(s,i="#475569"){return v(s,i)}},mounted(){const s=()=>{this.currentHash=window.location.hash.replace(/^#\/?/,"")||"accounts"};window.addEventListener("hashchange",s),s(),this.$store.dispatch("fetchAll")},template:`
      <div class="melodi-mail-spa-root">
        <!-- En-t\xEAte -->
        <div class="mail-hero">
          <div class="mail-hero-title-group">
            <div class="mail-hero-icon" aria-hidden="true">
              <img :src="icon('mail', '#0f294a')" alt="" />
            </div>
            <div>
              <h1 class="mail-hero-title">Messagerie & Serveurs SMTP</h1>
              <p class="mail-hero-subtitle">
                Configurez vos serveurs SMTP, orchestrez la strat\xE9gie multi-providers et suivez la file d'envoi.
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

        <!-- KPIs synth\xE9tiques -->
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
                <div class="mail-kpi-label">Strat\xE9gie</div>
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
                <div class="mail-kpi-sub">[[ monthlyQuotaStats.pct ]]% consomm\xE9</div>
              </div>
            </div>
          </div>
          <div class="col-6 col-lg-3">
            <div class="mail-kpi-card">
              <div class="mail-kpi-icon kpi-success" aria-hidden="true">
                <img :src="icon('history', '#16a34a')" alt="" />
              </div>
              <div class="mail-kpi-body">
                <div class="mail-kpi-label">Journal r\xE9cent</div>
                <div class="mail-kpi-value">[[ logsSummary.sent ]]</div>
                <div class="mail-kpi-sub">
                  envoy\xE9(s)<span v-if="logsSummary.failed"> \xB7 [[ logsSummary.failed ]] \xE9chec(s)</span><span v-if="logsSummary.queued"> \xB7 [[ logsSummary.queued ]] en file</span>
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
              <span>Strat\xE9gie & Providers</span>
              <span class="mail-nav-badge">[[ strategyProvidersCount ]]</span>
            </a>
            <a href="#/config" class="mail-nav-link" :class="{ active: currentHash === 'config' }" :aria-current="currentHash === 'config' ? 'page' : null" @click="navTo('config')">
              <img :src="icon('tune', currentHash === 'config' ? '#0f294a' : '#64748b')" class="mail-nav-icon" alt="" />
              <span>Param\xE8tres SMTP</span>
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
    `});t.use(d),t.use(u),t.mount(e)}document.readyState==="loading"?document.addEventListener("DOMContentLoaded",r):setTimeout(r,0);
//# sourceMappingURL=app.js.map
