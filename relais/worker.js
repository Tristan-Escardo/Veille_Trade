// Relais pour la courbe en direct des actions.
// La page de la veille ne peut pas interroger Yahoo Finance elle-même : Yahoo refuse les requêtes
// qui viennent d'un autre site. Ce petit programme, hébergé gratuitement chez Cloudflare (Workers),
// fait la requête à sa place et n'accepte que les demandes venant de ta page.
const PAGE = 'https://tristan-escardo.github.io';

export default {
  async fetch(requete) {
    const entetes = { 'Access-Control-Allow-Origin': PAGE, 'Vary': 'Origin', 'Cache-Control': 'no-store' };
    if (requete.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: { ...entetes, 'Access-Control-Allow-Methods': 'GET' } });
    }
    if ((requete.headers.get('Origin') || '') !== PAGE) {
      return new Response('Accès réservé à la page de la veille.', { status: 403, headers: entetes });
    }
    const u = new URL(requete.url);
    const s = u.searchParams.get('s') || '';
    const range = u.searchParams.get('range') || '1d';
    const interval = u.searchParams.get('interval') || '1m';
    if (!/^[A-Za-z0-9.^=-]{1,20}$/.test(s) || !/^[0-9a-z]{2,4}$/.test(range) || !/^[0-9a-z]{2,4}$/.test(interval)) {
      return new Response('Requête invalide.', { status: 400, headers: entetes });
    }
    const cible = 'https://query1.finance.yahoo.com/v8/finance/chart/' + encodeURIComponent(s)
      + '?range=' + range + '&interval=' + interval + '&includePrePost=false';
    const r = await fetch(cible, { headers: { 'User-Agent': 'Mozilla/5.0 (compatible; veille-boursiere/1.0)' } });
    return new Response(r.body, { status: r.status, headers: { ...entetes, 'Content-Type': 'application/json; charset=utf-8' } });
  },
};
