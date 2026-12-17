// @ts-nocheck
export const MailConfigView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-config' },
  data() {
    return {
      saving: false,
      form: {
        default_from: 'noreply@melodi.local',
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
          this.form.default_from = val.default_from || 'noreply@melodi.local';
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
