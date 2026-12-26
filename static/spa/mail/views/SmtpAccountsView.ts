// @ts-nocheck
export const SmtpAccountsView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-accounts' },
  data() {
    return {
      showForm: false,
      saving: false,
      testing: false,
      testingId: null,
      testResult: null,
      page: 1,
      perPage: 20,
      form: {
        smtp_id: '',
        name: '',
        host: '',
        port: 587,
        username: '',
        password: '',
        encryption: 'tls',
        from_email: '',
        from_name: '',
        max_per_month: 1000,
        is_active: true,
      },
    };
  },
  computed: {
    accounts() {
      return this.$store.state.smtpAccounts || [];
    },
    pagedAccounts() {
      const list = this.accounts;
      return (window as any).melodi?.pagination?.slice(list, this.page, this.perPage)
        ?? list.slice((this.page - 1) * this.perPage, this.page * this.perPage);
    },
  },
  methods: {
    onPageChange(page) {
      this.page = page;
    },
    onPerPageChange(perPage) {
      this.perPage = perPage;
      this.page = 1;
    },
    openNew() {
      this.form = {
        smtp_id: '',
        name: '',
        host: '',
        port: 587,
        username: '',
        password: '',
        encryption: 'tls',
        from_email: '',
        from_name: '',
        max_per_month: 1000,
        is_active: true,
      };
      this.testResult = null;
      this.showForm = true;
    },
    editAccount(acc) {
      this.form = {
        smtp_id: acc.smtp_id,
        name: acc.name || '',
        host: acc.host || '',
        port: acc.port || 587,
        username: acc.username || '',
        password: '',
        encryption: acc.encryption || 'tls',
        from_email: acc.from_email || '',
        from_name: acc.from_name || '',
        max_per_month: acc.max_per_month || 1000,
        is_active: acc.is_active !== false,
      };
      this.testResult = null;
      this.showForm = true;
    },
    cancelForm() {
      this.showForm = false;
      this.testResult = null;
    },
    async saveAccount() {
      this.saving = true;
      try {
        const ok = await this.$store.dispatch('saveSmtpAccount', this.form);
        if (ok) {
          this.showForm = false;
        }
      } finally {
        this.saving = false;
      }
    },
    async deleteAccount(smtpId) {
      if (!confirm('Supprimer ce compte SMTP ?')) return;
      await this.$store.dispatch('deleteSmtpAccount', smtpId);
    },
    quotaPercent(acc) {
      const sent = Number(acc?.sent_this_month || 0);
      const max = Number(acc?.max_per_month || 0);
      if (max <= 0) return 0;
      return Math.min(100, Math.round((sent / max) * 100));
    },
    quotaBarClass(acc) {
      const pct = this.quotaPercent(acc);
      if (pct >= 90) return 'is-danger';
      if (pct >= 75) return 'is-warn';
      return '';
    },
    accountInitials(name) {
      return String(name || 'S').trim().slice(0, 2).toUpperCase();
    },
    async testConnection(smtpId = null) {
      this.testing = true;
      this.testingId = smtpId || '__form__';
      this.testResult = null;
      try {
        const payload = smtpId ? { smtp_id: smtpId } : this.form;
        this.testResult = await this.$store.dispatch('testSmtpAccount', payload);
      } finally {
        this.testing = false;
        this.testingId = null;
      }
    },
  },
  mounted() {
    this.$store.dispatch('fetchSmtpAccounts');
  },
};
