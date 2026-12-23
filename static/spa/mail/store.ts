// @ts-nocheck
import { MelodiStore } from '/static/base/melodiJS/index.js';

function extractData(res: any, fallback: any = null): any {
  if (res === null || res === undefined) return fallback;
  let cur = res;
  if (cur && typeof cur === 'object' && 'data' in cur && cur.data !== undefined) {
    cur = cur.data;
  }
  if (cur && typeof cur === 'object' && 'data' in cur && cur.data !== undefined) {
    return cur.data;
  }
  return cur !== undefined ? cur : fallback;
}

function extractList(res: any): any[] {
  if (Array.isArray(res)) return res;
  if (res && Array.isArray(res.data)) return res.data;
  if (res && res.data && Array.isArray(res.data.data)) return res.data.data;
  const d = extractData(res);
  return Array.isArray(d) ? d : [];
}

export const store = new MelodiStore({
  state: {
    config: {
      default_from: 'noreply@melodi.local',
    },
    smtpAccounts: [],
    providers: [],
    strategy: {
      mode: 'failover_demote',
      ordered_provider_ids: [],
      check_dns_mx: false,
    },
    suppressions: [],
    testReport: null,
    logs: [],
    loading: false,
    error: null,
    successMessage: null,
  },

  mutations: {
    SET_CONFIG(state, cfg) {
      state.config = cfg || {};
    },
    SET_SMTP_ACCOUNTS(state, list) {
      state.smtpAccounts = list || [];
    },
    SET_PROVIDERS_DATA(state, payload) {
      if (!payload) {
        state.providers = [];
        state.strategy = { mode: 'failover_demote', ordered_provider_ids: [], check_dns_mx: false };
        return;
      }
      state.providers = Array.isArray(payload.providers) ? payload.providers : [];
      if (payload.strategy && typeof payload.strategy === 'object') {
        state.strategy = {
          mode: payload.strategy.mode || 'failover_demote',
          ordered_provider_ids: Array.isArray(payload.strategy.ordered_provider_ids)
            ? payload.strategy.ordered_provider_ids
            : [],
          check_dns_mx: Boolean(payload.strategy.check_dns_mx),
        };
      }
    },
    SET_SUPPRESSIONS(state, items) {
      state.suppressions = Array.isArray(items) ? items : [];
    },
    SET_TEST_REPORT(state, report) {
      state.testReport = report || null;
    },
    SET_LOGS(state, list) {
      state.logs = list || [];
    },
    SET_ERROR(state, err) {
      state.error = err;
    },
    SET_SUCCESS_MESSAGE(state, msg) {
      state.successMessage = msg;
    },
  },

  actions: {
    async fetchAll({ dispatch }) {
      await Promise.allSettled([
        dispatch('fetchConfig'),
        dispatch('fetchSmtpAccounts'),
        dispatch('fetchProviders'),
        dispatch('fetchSuppressions'),
        dispatch('fetchLogs'),
      ]);
    },

    async fetchConfig({ commit }) {
      try {
        const res = await window.melodi.api.get('/api/melodi_mail/config');
        const data = extractData(res);
        if (data) commit('SET_CONFIG', data);
      } catch (e: any) {
        commit('SET_ERROR', e.message || 'Erreur chargement configuration mail');
      }
    },

    async saveConfig({ commit, dispatch }, cfg) {
      commit('SET_ERROR', null);
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/config', cfg);
        const body = res?.data || res;
        if (body && body.success !== false) {
          commit('SET_SUCCESS_MESSAGE', body.message || 'Configuration e-mail enregistrée');
          await dispatch('fetchConfig');
          return true;
        }
        commit('SET_ERROR', body?.error || 'Erreur sauvegarde configuration');
        return false;
      } catch (e: any) {
        commit('SET_ERROR', e.message || 'Erreur réseau');
        return false;
      }
    },

    async fetchSmtpAccounts({ commit }) {
      try {
        const res = await window.melodi.api.get('/api/melodi_mail/smtp-accounts');
        commit('SET_SMTP_ACCOUNTS', extractList(res));
      } catch (e) {
        console.error('Erreur chargement comptes SMTP', e);
      }
    },

    async saveSmtpAccount({ commit, dispatch }, account) {
      commit('SET_ERROR', null);
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/smtp-accounts', account);
        const body = res?.data || res;
        if (body && body.success !== false) {
          commit('SET_SUCCESS_MESSAGE', body.message || 'Compte SMTP enregistré');
          await dispatch('fetchSmtpAccounts');
          await dispatch('fetchProviders');
          return true;
        }
        commit('SET_ERROR', body?.error || 'Erreur enregistrement SMTP');
        return false;
      } catch (e: any) {
        commit('SET_ERROR', e.message || 'Erreur réseau');
        return false;
      }
    },

    async deleteSmtpAccount({ commit, dispatch }, smtpId) {
      commit('SET_ERROR', null);
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/smtp-accounts/delete', { smtp_id: smtpId });
        const body = res?.data || res;
        if (body && body.success !== false) {
          commit('SET_SUCCESS_MESSAGE', body.message || 'Compte SMTP supprimé');
          await dispatch('fetchSmtpAccounts');
          await dispatch('fetchProviders');
          return true;
        }
        commit('SET_ERROR', body?.error || 'Erreur suppression SMTP');
        return false;
      } catch (e: any) {
        commit('SET_ERROR', e.message || 'Erreur réseau');
        return false;
      }
    },

    async testSmtpAccount({ commit }, payload) {
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/smtp-accounts/test', payload);
        return res?.data || res || { success: false, message: 'Réponse vide' };
      } catch (e: any) {
        return { success: false, message: e.message || 'Erreur de test' };
      }
    },

    async sendEmail({ commit, dispatch }, payload) {
      commit('SET_ERROR', null);
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/send', payload);
        const body = res?.data || res;
        if (body && body.success !== false) {
          commit('SET_SUCCESS_MESSAGE', body.message || 'E-mail envoyé avec succès');
          await dispatch('fetchLogs');
          await dispatch('fetchSmtpAccounts');
          return true;
        }
        commit('SET_ERROR', body?.error || 'Échec de l\'envoi');
        return false;
      } catch (e: any) {
        commit('SET_ERROR', e.message || 'Erreur lors de l\'envoi');
        return false;
      }
    },

    async sendBulkEmail({ commit, dispatch }, payload) {
      commit('SET_ERROR', null);
      commit('SET_SUCCESS_MESSAGE', null);
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/send-bulk', payload);
        const body = res?.data || res;
        if (body && body.success !== false) {
          commit('SET_SUCCESS_MESSAGE', body.message || 'Envoi groupé mis en file d\'attente');
          await dispatch('fetchLogs');
          return body;
        }
        commit('SET_ERROR', body?.error || 'Échec de l\'envoi groupé');
        return null;
      } catch (e: any) {
        commit('SET_ERROR', (e && e.data && e.data.error) || e.message || 'Erreur lors de l\'envoi groupé');
        return null;
      }
    },

    async fetchBatchStatus(_, batchId: string) {
      try {
        const res = await window.melodi.api.get(
          `/api/melodi_mail/batches/status?batch_id=${encodeURIComponent(batchId)}`,
          { cache: false }
        );
        return res?.data || res || null;
      } catch {
        return null;
      }
    },

    async fetchLogs({ commit }, filter: any = '') {
      try {
        const params = new URLSearchParams();
        if (typeof filter === 'string') {
          if (filter) params.set('status', filter);
        } else if (filter && typeof filter === 'object') {
          if (filter.status) params.set('status', filter.status);
          if (filter.batchId) params.set('batch_id', filter.batchId);
        }
        const qs = params.toString();
        const url = qs ? `/api/melodi_mail/logs?${qs}` : '/api/melodi_mail/logs';
        const res = await window.melodi.api.get(url);
        commit('SET_LOGS', extractList(res));
      } catch (e) {
        console.error('Erreur chargement logs mail', e);
      }
    },

    async retryLog({ commit, dispatch }, logId: string) {
      commit('SET_ERROR', null);
      commit('SET_SUCCESS_MESSAGE', null);
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/logs/retry', { log_id: logId });
        const body = res?.data || res;
        if (body && body.success !== false) {
          commit('SET_SUCCESS_MESSAGE', body.message || 'E-mail remis en file d\'attente');
          await dispatch('fetchLogs');
          return true;
        }
        commit('SET_ERROR', body?.error || 'Impossible de relancer cet e-mail');
        return false;
      } catch (e: any) {
        commit('SET_ERROR', (e && e.data && e.data.error) || e.message || 'Erreur lors de la relance');
        return false;
      }
    },

    async fetchProviders({ commit }) {
      try {
        const res = await window.melodi.api.get('/api/melodi_mail/providers');
        const data = extractData(res);
        if (data) commit('SET_PROVIDERS_DATA', data);
        return data;
      } catch (e: any) {
        commit('SET_ERROR', e.message || 'Erreur chargement des fournisseurs');
        return null;
      }
    },

    async saveStrategy({ commit }, payload) {
      commit('SET_ERROR', null);
      commit('SET_SUCCESS_MESSAGE', null);
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/strategy', payload);
        const body = res?.data || res;
        const data = extractData(res);
        if (data) commit('SET_PROVIDERS_DATA', data);
        if (body && body.success !== false) {
          commit('SET_SUCCESS_MESSAGE', body.message || "Stratégie d'envoi enregistrée avec succès");
          return true;
        }
        commit('SET_ERROR', body?.error || 'Erreur enregistrement stratégie');
        return false;
      } catch (e: any) {
        commit('SET_ERROR', (e && e.data && e.data.error) || e.message || 'Erreur réseau');
        return false;
      }
    },

    async testStrategy({ commit, dispatch }, payload) {
      commit('SET_ERROR', null);
      commit('SET_SUCCESS_MESSAGE', null);
      try {
        const reqPayload: any = { to: payload.to };
        if (payload.subject) reqPayload.subject = payload.subject;
        if (payload.provider) reqPayload.provider = payload.provider;

        const res = await window.melodi.api.post('/api/melodi_mail/strategy/test', reqPayload);
        const body = res?.data || res;
        const data = extractData(res);
        if (data) {
          commit('SET_PROVIDERS_DATA', data);
          if (data.report && !payload.silentGlobalReport) {
            commit('SET_TEST_REPORT', data.report);
          }
        }
        if (body && body.success) {
          commit('SET_SUCCESS_MESSAGE', body.message || 'E-mail de test envoyé avec succès');
        } else {
          commit('SET_ERROR', (body && (body.message || body.error)) || "Échec de l'envoi de test");
        }
        await dispatch('fetchLogs');
        await dispatch('fetchSmtpAccounts');
        return data && data.report ? data.report : null;
      } catch (e: any) {
        commit('SET_ERROR', (e && e.data && e.data.error) || e.message || 'Erreur lors du test');
        return null;
      }
    },

    async fetchSuppressions({ commit }) {
      try {
        const res = await window.melodi.api.get('/api/melodi_mail/suppressions');
        const list = extractList(res);
        commit('SET_SUPPRESSIONS', list);
        return list;
      } catch (e) {
        return [];
      }
    },

    async removeSuppression({ commit }, email: string) {
      commit('SET_ERROR', null);
      try {
        const res = await window.melodi.api.post('/api/melodi_mail/suppressions/remove', { email });
        const list = extractList(res);
        commit('SET_SUPPRESSIONS', list);
        const body = res?.data || res;
        commit('SET_SUCCESS_MESSAGE', (body && body.message) || 'Adresse débloquée');
        return true;
      } catch (e: any) {
        commit('SET_ERROR', (e && e.data && e.data.error) || e.message || 'Erreur déblocage');
        return false;
      }
    },
  },
});
