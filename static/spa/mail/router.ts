// @ts-nocheck
import { MelodiRouter } from '/static/base/melodiJS/index.js';
import { MailConfigView } from './views/MailConfigView.js';
import { SmtpAccountsView } from './views/SmtpAccountsView.js';
import { MailStrategyView } from './views/MailStrategyView.js';
import { SendTestMailView } from './views/SendTestMailView.js';
import { MailLogsView } from './views/MailLogsView.js';

export const router = new MelodiRouter({
  mode: 'hash',
  routes: [
    { path: '/', name: 'mail-root', component: SmtpAccountsView },
    { path: '/accounts', name: 'mail-accounts', component: SmtpAccountsView },
    { path: '/strategy', name: 'mail-strategy', component: MailStrategyView },
    { path: '/config', name: 'mail-config', component: MailConfigView },
    { path: '/send', name: 'mail-send', component: SendTestMailView },
    { path: '/logs', name: 'mail-logs', component: MailLogsView },
    { path: '*', name: 'mail-fallback', component: SmtpAccountsView },
  ],
});
