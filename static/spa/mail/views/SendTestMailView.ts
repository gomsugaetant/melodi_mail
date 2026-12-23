// @ts-nocheck
export const SendTestMailView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-send' },
  data() {
    return {
      mode: 'single', // 'single' | 'bulk'
      sending: false,
      activeBatch: null,
      batchTimer: null,
      form: {
        to: '',
        recipients_raw: '',
        subject: 'Test de messagerie MELODI ERP',
        text_body: 'Ceci est un message de test envoyé depuis le module melodi_mail.',
        smtp_id: '',
      },
    };
  },
  computed: {
    accounts() {
      return this.$store.state.smtpAccounts || [];
    },
    parsedRecipients() {
      const raw = String(this.form.recipients_raw || '');
      const items = raw
        .split(/[\r\n,;]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const seen = new Set();
      return items.filter((addr) => {
        const k = addr.toLowerCase();
        if (seen.has(k)) return false;
        seen.add(k);
        return true;
      });
    },
  },
  methods: {
    setMode(m) {
      this.mode = m;
    },
    stopBatchPolling() {
      if (this.batchTimer) {
        clearInterval(this.batchTimer);
        this.batchTimer = null;
      }
    },
    startBatchPolling(batchId) {
      this.stopBatchPolling();
      const poll = async () => {
        const status = await this.$store.dispatch('fetchBatchStatus', batchId);
        if (status && status.batch_id) {
          this.activeBatch = status;
          if (status.done) {
            this.stopBatchPolling();
            this.$store.dispatch('fetchLogs');
            this.$store.dispatch('fetchSmtpAccounts');
          }
        }
      };
      poll();
      this.batchTimer = setInterval(poll, 1500);
    },
    openBatchInLogs() {
      if (!this.activeBatch?.batch_id) return;
      sessionStorage.setItem('melodi_mail_batch_filter', this.activeBatch.batch_id);
      window.location.hash = '#/logs';
    },
    async send() {
      if (this.mode === 'bulk') {
        if (!this.parsedRecipients.length) return;
        this.sending = true;
        try {
          const res = await this.$store.dispatch('sendBulkEmail', {
            recipients: this.parsedRecipients,
            subject: this.form.subject,
            text_body: this.form.text_body,
            smtp_id: this.form.smtp_id || undefined,
          });
          if (res && res.batch_id) {
            this.activeBatch = {
              batch_id: res.batch_id,
              total: res.total_recipients || this.parsedRecipients.length,
              queued: res.total_recipients || this.parsedRecipients.length,
              sent: 0,
              failed: 0,
              progress_pct: 0,
              done: false,
            };
            this.startBatchPolling(res.batch_id);
          }
        } finally {
          this.sending = false;
        }
        return;
      }

      if (!this.form.to) return;
      this.sending = true;
      try {
        await this.$store.dispatch('sendEmail', {
          to: this.form.to,
          subject: this.form.subject,
          text_body: this.form.text_body,
          smtp_id: this.form.smtp_id || undefined,
        });
      } finally {
        this.sending = false;
      }
    },
  },
  mounted() {
    this.$store.dispatch('fetchSmtpAccounts');
  },
  unmounted() {
    this.stopBatchPolling();
  },
};
