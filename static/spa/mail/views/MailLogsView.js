const t={delimiters:["[[","]]"],template:{el:"#tpl-mail-logs"},computed:{logs(){return this.$store.state.logs||[]}},methods:{refresh(){this.$store.dispatch("fetchLogs")}},mounted(){this.$store.dispatch("fetchLogs")}};export{t as MailLogsView};
//# sourceMappingURL=MailLogsView.js.map
