// @ts-nocheck
export const MailLogsView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-logs' },
  data() {
    return {
      statusFilter: '',
      batchFilter: '',
      retryingLogId: null,
    };
  },
  computed: {
    logs() {
      return this.$store.state.logs || [];
    },
  },
  methods: {
    refresh() {
      this.$store.dispatch('fetchLogs', {
        status: this.statusFilter,
        batchId: this.batchFilter,
      });
    },
    filterByBatch(batchId) {
      this.batchFilter = batchId || '';
      this.refresh();
    },
    clearBatchFilter() {
      this.batchFilter = '';
      this.refresh();
    },
    async retry(logId) {
      if (this.retryingLogId) return;
      this.retryingLogId = logId;
      try {
        await this.$store.dispatch('retryLog', logId);
      } finally {
        this.retryingLogId = null;
      }
    },
    statusBadgeClass(status) {
      if (status === 'sent') return 'ds-badge-success';
      if (status === 'queued' || status === 'sending') return 'ds-badge-info';
      if (status === 'retrying') return 'ds-badge-warning';
      return 'ds-badge-danger';
    },
  },
  mounted() {
    const savedBatch = sessionStorage.getItem('melodi_mail_batch_filter');
    if (savedBatch) {
      this.batchFilter = savedBatch;
      sessionStorage.removeItem('melodi_mail_batch_filter');
    }
    this.refresh();
  },
};
