// @ts-nocheck
export const MailStrategyView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-strategy' },
  data() {
    return {
      savingStrategy: false,
      testingStrategy: false,
      removingSuppressionEmail: null,
      draftOrder: [],
      draftMode: 'failover_demote',
      draftCheckDnsMx: false,
      draggedId: null,
      dragOverId: null,
      testTo: '',
      testSubject: 'Test de stratégie MELODI Mail',
      testTargetProvider: '',
      openTestProviderId: null,
      providerTestTo: '',
      testingProviderId: null,
      providerTestResults: {},
      selectedPage: 1,
      selectedPerPage: 20,
      availablePage: 1,
      availablePerPage: 20,
      suppressionsPage: 1,
      suppressionsPerPage: 20,
    };
  },
  computed: {
    providers() {
      return this.$store.state.providers || [];
    },
    providerMap() {
      const map = {};
      for (const p of this.providers) {
        map[p.id] = p;
      }
      return map;
    },
    savedStrategy() {
      return (
        this.$store.state.strategy || {
          mode: 'failover_demote',
          ordered_provider_ids: [],
          check_dns_mx: false,
        }
      );
    },
    selectedProviders() {
      return this.draftOrder.map((id) => this.providerMap[id]).filter(Boolean);
    },
    selectedOffset() {
      return Math.max(0, (this.selectedPage - 1) * this.selectedPerPage);
    },
    pagedSelectedProviders() {
      const list = this.selectedProviders;
      return (window as any).melodi?.pagination?.slice(list, this.selectedPage, this.selectedPerPage)
        ?? list.slice((this.selectedPage - 1) * this.selectedPerPage, this.selectedPage * this.selectedPerPage);
    },
    availableProviders() {
      const selectedSet = new Set(this.draftOrder);
      return this.providers.filter((p) => !selectedSet.has(p.id));
    },
    pagedAvailableProviders() {
      const list = this.availableProviders;
      return (window as any).melodi?.pagination?.slice(list, this.availablePage, this.availablePerPage)
        ?? list.slice((this.availablePage - 1) * this.availablePerPage, this.availablePage * this.availablePerPage);
    },
    suppressions() {
      return this.$store.state.suppressions || [];
    },
    pagedSuppressions() {
      const list = this.suppressions;
      return (window as any).melodi?.pagination?.slice(list, this.suppressionsPage, this.suppressionsPerPage)
        ?? list.slice((this.suppressionsPage - 1) * this.suppressionsPerPage, this.suppressionsPage * this.suppressionsPerPage);
    },
    testReport() {
      return this.$store.state.testReport || null;
    },
    activeCount() {
      return this.draftOrder.length;
    },
    hasChanges() {
      const savedIds = this.savedStrategy.ordered_provider_ids || [];
      if (this.draftMode !== (this.savedStrategy.mode || 'failover_demote')) return true;
      if (Boolean(this.draftCheckDnsMx) !== Boolean(this.savedStrategy.check_dns_mx)) return true;
      if (this.draftOrder.length !== savedIds.length) return true;
      for (let i = 0; i < this.draftOrder.length; i++) {
        if (this.draftOrder[i] !== savedIds[i]) return true;
      }
      return false;
    },
  },
  methods: {
    syncDraftFromStore() {
      const st = this.savedStrategy;
      const validIds = new Set(this.providers.map((p) => p.id));
      const ordered = (st.ordered_provider_ids || []).filter((id) => validIds.has(id));
      this.draftOrder = [...ordered];
      this.draftMode = st.mode || 'failover_demote';
      this.draftCheckDnsMx = Boolean(st.check_dns_mx);
    },
    async refresh() {
      await Promise.all([
        this.$store.dispatch('fetchProviders'),
        this.$store.dispatch('fetchSuppressions'),
      ]);
      this.syncDraftFromStore();
    },
    resetDraft() {
      this.syncDraftFromStore();
    },
    onSelectedPageChange(page) {
      this.selectedPage = page;
    },
    onSelectedPerPageChange(perPage) {
      this.selectedPerPage = perPage;
      this.selectedPage = 1;
    },
    onAvailablePageChange(page) {
      this.availablePage = page;
    },
    onAvailablePerPageChange(perPage) {
      this.availablePerPage = perPage;
      this.availablePage = 1;
    },
    onSuppressionsPageChange(page) {
      this.suppressionsPage = page;
    },
    onSuppressionsPerPageChange(perPage) {
      this.suppressionsPerPage = perPage;
      this.suppressionsPage = 1;
    },
    addToStrategy(provider) {
      if (this.hasValidationError(provider)) return;
      if (!this.draftOrder.includes(provider.id)) {
        this.draftOrder = [...this.draftOrder, provider.id];
      }
    },
    removeFromStrategy(providerId) {
      if (this.draftOrder.length <= 1) return;
      this.draftOrder = this.draftOrder.filter((id) => id !== providerId);
    },
    moveUp(index) {
      if (index <= 0) return;
      const copy = [...this.draftOrder];
      const tmp = copy[index - 1];
      copy[index - 1] = copy[index];
      copy[index] = tmp;
      this.draftOrder = copy;
    },
    moveDown(index) {
      if (index >= this.draftOrder.length - 1) return;
      const copy = [...this.draftOrder];
      const tmp = copy[index + 1];
      copy[index + 1] = copy[index];
      copy[index] = tmp;
      this.draftOrder = copy;
    },
    onDragStart(providerId, ev) {
      this.draggedId = providerId;
      if (ev && ev.dataTransfer) {
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', providerId);
      }
    },
    onDragOver(providerId, ev) {
      if (!this.draggedId || this.draggedId === providerId) return;
      if (ev) ev.preventDefault();
      this.dragOverId = providerId;
    },
    onDragLeave(providerId) {
      if (this.dragOverId === providerId) this.dragOverId = null;
    },
    onDrop(targetId, ev) {
      if (ev) ev.preventDefault();
      const sourceId = this.draggedId;
      this.draggedId = null;
      this.dragOverId = null;
      if (!sourceId || sourceId === targetId) return;
      const copy = this.draftOrder.filter((id) => id !== sourceId);
      const targetIdx = copy.indexOf(targetId);
      if (targetIdx === -1) return;
      copy.splice(targetIdx, 0, sourceId);
      this.draftOrder = copy;
    },
    onDragEnd() {
      this.draggedId = null;
      this.dragOverId = null;
    },
    async saveStrategy() {
      if (this.savingStrategy || !this.draftOrder.length) return;
      this.savingStrategy = true;
      try {
        const ok = await this.$store.dispatch('saveStrategy', {
          ordered_provider_ids: [...this.draftOrder],
          mode: this.draftMode,
          check_dns_mx: Boolean(this.draftCheckDnsMx),
        });
        if (ok) this.syncDraftFromStore();
      } finally {
        this.savingStrategy = false;
      }
    },
    toggleProviderTest(provider) {
      if (this.hasValidationError(provider)) return;
      if (this.openTestProviderId === provider.id) {
        this.openTestProviderId = null;
        return;
      }
      this.openTestProviderId = provider.id;
      if (!this.providerTestTo && this.testTo) {
        this.providerTestTo = this.testTo;
      }
    },
    async runProviderTest(provider) {
      if (this.testingProviderId || !this.providerTestTo.trim()) return;
      this.testingProviderId = provider.id;
      try {
        const report = await this.$store.dispatch('testStrategy', {
          to: this.providerTestTo.trim(),
          subject: `Test direct (${provider.name}) — MELODI Mail`,
          provider: provider.id,
          silentGlobalReport: true,
        });
        if (report) {
          this.providerTestResults = {
            ...this.providerTestResults,
            [provider.id]: report,
          };
        }
        this.testTo = this.providerTestTo.trim();
        this.syncDraftFromStore();
        await this.$store.dispatch('fetchSuppressions');
      } finally {
        this.testingProviderId = null;
      }
    },
    async runStrategyTest() {
      if (this.testingStrategy || !this.testTo.trim()) return;
      this.testingStrategy = true;
      try {
        await this.$store.dispatch('testStrategy', {
          to: this.testTo.trim(),
          subject: this.testSubject.trim() || 'Test de stratégie MELODI Mail',
          provider: this.testTargetProvider || undefined,
        });
        this.syncDraftFromStore();
        await this.$store.dispatch('fetchSuppressions');
      } finally {
        this.testingStrategy = false;
      }
    },
    async removeSuppression(email) {
      if (this.removingSuppressionEmail) return;
      this.removingSuppressionEmail = email;
      try {
        await this.$store.dispatch('removeSuppression', email);
      } finally {
        this.removingSuppressionEmail = null;
      }
    },
    hasValidationError(provider) {
      return !!(provider && provider.extra && provider.extra.validation_error);
    },
    isAccountDisabled(provider) {
      return Boolean(provider && provider.extra && provider.extra.account_active === false);
    },
    quotaPercent(provider) {
      if (!provider || !provider.extra || !provider.extra.quota_max) return null;
      const used = Number(provider.extra.quota_used || 0);
      const max = Number(provider.extra.quota_max || 0);
      if (max <= 0) return null;
      return Math.min(100, Math.round((used / max) * 100));
    },
    formatFailureReason(reason) {
      const labels = {
        recipient_syntax_invalid: 'Adresse destinataire invalide (syntaxe)',
        recipient_domain_nonexistent: 'Domaine destinataire inexistant (DNS)',
        recipient_mailbox_nonexistent: 'Boîte destinataire inexistante (5xx)',
        recipient_suppressed: 'Adresse bloquée (liste anti-rebond)',
        local_network_unavailable: 'Réseau local / DNS indisponible',
        attachment_invalid: 'Pièce jointe invalide',
        message_invalid: 'Message invalide ou trop volumineux',
        provider_auth_failed: 'Authentification provider refusée',
        provider_quota_exceeded: 'Quota mensuel / débit dépassé',
        provider_unavailable: 'Serveur provider indisponible',
        provider_timeout: 'Délai de connexion dépassé (timeout)',
        provider_rejected_sender: 'Expéditeur / relais rejeté par le provider',
        provider_disabled: 'Compte provider désactivé',
        provider_misconfigured: 'Provider mal configuré',
        provider_unknown_error: 'Erreur technique du provider',
      };
      return labels[reason] || reason || '—';
    },
  },
  mounted() {
    this.refresh();
  },
};
