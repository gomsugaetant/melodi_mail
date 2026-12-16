// @ts-nocheck
export const SendTestMailView = {
  delimiters: ['[[', ']]'],
  template: { el: '#tpl-mail-send' },
  data() {
    return {
      sending: false,
      form: {
        to: '',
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
  },
  methods: {
    async send() {
      if (!this.form.to) return;
      this.sending = true;
      try {
        await this.$store.dispatch('sendEmail', this.form);
      } finally {
        this.sending = false;
      }
    },
  },
  mounted() {
    this.$store.dispatch('fetchSmtpAccounts');
  },
};
