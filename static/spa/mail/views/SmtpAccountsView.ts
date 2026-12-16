// @ts-nocheck
export const SmtpAccountsView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-accounts' },
  data() {
    return {
      showForm: false,
      saving: false,
      testing: false,
      testResult: null,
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
  },
  methods: {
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
    async testConnection(smtpId = null) {
      this.testing = true;
      this.testResult = null;
      try {
        const payload = smtpId ? { smtp_id: smtpId } : this.form;
        this.testResult = await this.$store.dispatch('testSmtpAccount', payload);
      } finally {
        this.testing = false;
      }
    },
  },
  mounted() {
    this.$store.dispatch('fetchSmtpAccounts');
  },
};
