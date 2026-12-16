"""Documentation retirée de la version publique."""
from db.core import get_db_context, fetchone

TEXTE_AVANT_PLANCHER = (" Dépense antérieure au plancher, non modifiable : la régularisation de cette année "
                        "se saisit à la main.")

def annoter_plancher(points, conn=None):
    """Documentation retirée de la version publique."""
    from db.plancher import date_plancher
    ids = set()
    for p in points:
        if p.get('id_depense'):
            ids.add(p['id_depense'])
        ids.update(p.get('ids_depenses') or [])
    if not ids:
        return points
    liste = sorted(ids)
    marques = ','.join('?' * len(liste))
    if conn is None:
        with get_db_context() as c:
            dates = {r['id_depense']: (r['date_depense'] or '') for r in c.execute(
                f"SELECT id_depense, date_depense FROM depenses WHERE id_depense IN ({marques})", liste).fetchall()}
            plancher = date_plancher(c)
    else:
        dates = {r['id_depense']: (r['date_depense'] or '') for r in conn.execute(
            f"SELECT id_depense, date_depense FROM depenses WHERE id_depense IN ({marques})", liste).fetchall()}
        plancher = date_plancher(conn)

    def _modifiable(id_dep):
        return dates.get(id_dep, '') >= plancher

    resultat = []
    for p in points:
        visees = ([p['id_depense']] if p.get('id_depense') else []) + list(p.get('ids_depenses') or [])
        if not visees:
            resultat.append(p)
            continue
        q = dict(p)
        q['lien_modification'] = bool(p.get('id_depense')) and _modifiable(p['id_depense'])
        q['ids_modifiables'] = [i for i in (p.get('ids_depenses') or []) if _modifiable(i)]
        if not all(_modifiable(i) for i in visees):
            q['message'] = p['message'] + TEXTE_AVANT_PLANCHER
            if not q['lien_modification'] and not q['ids_modifiables'] and p['niveau'] == 'bloquant':
                q['niveau'] = 'a_verifier'
        resultat.append(q)
    return resultat

def controle_enregistrement_a1(f, annee, lignes_ventilation):
    """Documentation retirée de la version publique."""
    from db.loyers import lire_cle_teom, composer_pour_enregistrement, CLE_ENREGISTREE, NIVEAU_BLOQUANT
    from helpers import montant_fr
    id_loc = (f.get('id_locataire') or '').strip()
    res = {'refus': None, 'extra': {}, 'cle_pdm': None, 'cle_posee': 'cle_teom' in f, 'composition': None}
    try:
        res['cle_pdm'] = lire_cle_teom(f.get('cle_teom'))
    except ValueError as e:
        res['refus'] = f"{e} Rien n'a été enregistré : corrigez la part du local, ou videz le champ."
        return res
    lignes = lignes_ventilation or []
    comp = composer_pour_enregistrement(id_loc, annee, lignes, res['cle_pdm'] if res['cle_posee'] else CLE_ENREGISTREE)
    res['composition'] = comp
    bloquants = [p['message'] for p in comp['points'] if p['niveau'] == NIVEAU_BLOQUANT]
    if (f.get('statut') or '') == 'Régularisé' and bloquants:
        res['refus'] = ("le statut « Régularisé » est refusé tant qu'un point bloquant subsiste : "
                        + ' / '.join(bloquants)
                        + " Levez-le, ou enregistrez avec le statut « À régulariser » (brouillon).")
        return res
    if lignes and not (f.get('maj_total') or '').strip():
        reg = fetchone("SELECT charges_reelles, archive FROM regularisations_charges WHERE id_reg = ?",
                       (f"REG-{annee}-{id_loc}",))
        if reg and reg['archive'] in (0, None):
            def _recup(liste):
                return sum(int(lg.get('quote_part_locataire') or 0) for lg in liste
                           if int(lg['recuperable'] if lg.get('recuperable') is not None else 1) == 1)
            stockees = [dict(r) for r in _lignes_stockees(f"REG-{annee}-{id_loc}")]
            supplement_ancien = int(reg['charges_reelles'] or 0) - _recup(stockees)
            supplement_nouveau = int(comp['total']) - _recup(lignes)
            if supplement_ancien != supplement_nouveau:
                ancien, nouveau = int(reg['charges_reelles'] or 0), int(comp['total'])
                res['refus'] = (f"le total recalculé passe de {montant_fr(ancien)} à {montant_fr(nouveau)} (une dépense, "
                                "la clé TEOM ou un point a changé depuis l'enregistrement). Cochez « Mettre à jour le "
                                f"total » pour l'enregistrer ; sinon l'ancien total ({montant_fr(ancien)}) est conservé.")
                res['extra'] = {'maj_total_propose': {'ancien': ancien, 'nouveau': nouveau}}
    return res

def _lignes_stockees(id_reg):
    with get_db_context() as conn:
        return conn.execute("SELECT * FROM regularisation_lignes WHERE id_reg = ?", (id_reg,)).fetchall()
