// @ts-nocheck
export const MailLogsView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-logs' },
  data() {
    return {
      statusFilter: '',
      batchFilter: '',
      retryingLogId: null,
      page: 1,
      perPage: 20,
    };
  },
  computed: {
    logs() {
      return this.$store.state.logs || [];
    },
    pagedLogs() {
      const list = this.logs;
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
    refresh() {
      this.page = 1;
      this.$store.dispatch('fetchLogs', {
        status: this.statusFilter,
        batchId: this.batchFilter,
      });
    },
    filterByBatch(batchId) {
      this.batchFilter = batchId || '';
      this.page = 1;
      this.refresh();
    },
    clearBatchFilter() {
      this.batchFilter = '';
      this.page = 1;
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
