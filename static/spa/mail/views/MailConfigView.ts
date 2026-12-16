// @ts-nocheck
export const MailConfigView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-config' },
  data() {
    return {
      saving: false,
      form: {
        email_backend: 'smtp',
        default_from: 'noreply@melodi.local',
        aws_ses_region: 'us-east-1',
        aws_ses_access_key_id: '',
        aws_ses_secret_access_key: '',
        postfix_host: 'localhost',
        postfix_port: 25,
      },
    };
  },
  computed: {
    config() {
      return this.$store.state.config || {};
    },
  },
  watch: {
    config: {
      immediate: true,
      handler(val) {
        if (val) {
          this.form.email_backend = val.email_backend || 'smtp';
          this.form.default_from = val.default_from || 'noreply@melodi.local';
          this.form.aws_ses_region = val.aws_ses_region || 'us-east-1';
          this.form.aws_ses_access_key_id = val.aws_ses_access_key_id || '';
          this.form.postfix_host = val.postfix_host || 'localhost';
          this.form.postfix_port = val.postfix_port || 25;
        }
      },
    },
  },
  methods: {
    async save() {
      this.saving = true;
      try {
        await this.$store.dispatch('saveConfig', this.form);
      } finally {
        this.saving = false;
      }
    },
  },
  mounted() {
    this.$store.dispatch('fetchConfig');
  },
};
