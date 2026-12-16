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
      email_backend: 'smtp',
      default_from: 'noreply@melodi.local',
      aws_ses_region: 'us-east-1',
      aws_ses_access_key_id: '',
      postfix_host: 'localhost',
      postfix_port: 25,
    },
    smtpAccounts: [],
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

    async fetchLogs({ commit }) {
      try {
        const res = await window.melodi.api.get('/api/melodi_mail/logs');
        commit('SET_LOGS', extractList(res));
      } catch (e) {
        console.error('Erreur chargement logs mail', e);
      }
    },
  },
});
