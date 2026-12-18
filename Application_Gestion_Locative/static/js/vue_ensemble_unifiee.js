(function () {
  'use strict';
  const source=document.getElementById('vue-ensemble-liens');
  if(!source || !location.hash) return;
  const liens=JSON.parse(source.textContent), fragment=new URLSearchParams(location.hash.slice(1));
  let noeud=null, societe=fragment.get('societe'), lecture=null;
  if(fragment.has('noeud')) noeud=fragment.get('noeud');
  if(fragment.has('carte')) {
    try { const etat=JSON.parse(fragment.get('carte')); if(etat && etat.v===1){societe=etat.societe;lecture=etat.vue;if(etat.noeud)noeud=etat.noeud.type+':'+etat.noeud.id;} } catch(_) {}
  }

  function cheminDeMemeOrigine(brut) {
    let u;
    try { u = new URL(brut, location.origin); } catch (_) { return null; }
    if (u.origin !== location.origin) return null;
    return u.pathname + u.search + u.hash;
  }
  const cheminNoeud=noeud && typeof liens[noeud]==='string' ? cheminDeMemeOrigine(liens[noeud]) : null;
  if(cheminNoeud!==null && adresseLocaleSure(cheminNoeud)) { location.replace(cheminNoeud); return; }
  const cheminSociete=societe && !lecture && typeof liens['societe:'+societe]==='string' ? cheminDeMemeOrigine(liens['societe:'+societe]) : null;
  if(cheminSociete!==null && adresseLocaleSure(cheminSociete)) { location.replace(cheminSociete); return; }
  if(lecture && ['societe','intermediaire','detenteur'].includes(lecture)) {
    const url=new URL(location.href);url.hash='';url.searchParams.set('lecture',lecture);
    if(societe && liens['societe:'+societe])url.searchParams.set('id_societe',societe);
    location.replace(url.href);return;
  }
  if(noeud){const message=document.createElement('p');message.className='alert alert-info';message.textContent='Cet ancien repère n’est plus disponible. Choisissez un dossier dans la vue d’ensemble.';document.querySelector('.un-vue-ensemble').prepend(message);}
})();
