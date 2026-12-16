"""Documentation retirée de la version publique."""
from datetime import date

from db.core import fetchall

TRIMESTRIELLE = 'Trimestrielle'
AIDE_TRIMESTRIELLE = "Ce locataire reçoit sa quittance chaque trimestre (choix de sa fiche)."
REFUS_MENSUELLE_TRIMESTRIEL = ("Ce locataire reçoit sa quittance chaque trimestre (choix de sa fiche) : "
                               "choisissez la période trimestrielle.")
INFOBULLE_TRIMESTRE ="Quittance du trimestre"
INFOBULLE_DOCUMENT = "Quittance ou reçu du mois"

def periodicites_quittance():
    """Documentation retirée de la version publique."""
    return {r['id_locataire']: (r['periodicite_quittance'] or 'Mensuelle')
            for r in fetchall("SELECT id_locataire, periodicite_quittance FROM locataires", ())}

def hors_trimestriels(lignes):
    """Documentation retirée de la version publique."""
    trimestriels = {i for i, p in periodicites_quittance().items() if p == TRIMESTRIELLE}
    return [l for l in lignes if l.get('id_locataire') not in trimestriels]

def refus_periode_mensuelle(id_locataire, type_periode):
    """Documentation retirée de la version publique."""
    if (type_periode or 'mensuelle') == 'trimestrielle':
        return None
    if periodicites_quittance().get(id_locataire) != TRIMESTRIELLE:
        return None
    return REFUS_MENSUELLE_TRIMESTRIEL

def nom_court(annee, trimestre):
    """Documentation retirée de la version publique."""
    return f"{int(trimestre)}T{int(annee) % 100:02d}"

def trimestre_propose_a_la_date(aujourdhui):
    """Documentation retirée de la version publique."""
    from db.loyers import trimestre_a_proposer
    precedent = date(aujourdhui.year - 1, 12, 1) if aujourdhui.month == 1 else date(aujourdhui.year, aujourdhui.month - 1, 1)
    annee, trimestre, _ = trimestre_a_proposer(precedent.strftime('%Y-%m'))
    return annee, trimestre

def periode_lien_cloture(mois, periodicite):
    """Documentation retirée de la version publique."""
    if periodicite != TRIMESTRIELLE:
        return None
    from db.loyers import trimestre_a_proposer
    propose = trimestre_a_proposer(mois)
    if propose is None:
        return None
    annee, trimestre, _ = propose
    return {'type_periode': 'trimestrielle', 'annee': str(annee), 'trimestre': str(trimestre), 'infobulle': INFOBULLE_TRIMESTRE}

def quittances_du_trimestre(annee, trimestre, id_locataire=None):
    """Documentation retirée de la version publique."""
    from db.loyers import get_quittance_trimestrielle
    lignes = []
    for r in fetchall("SELECT id_locataire FROM locataires WHERE periodicite_quittance=? AND archive=0 "
                      "ORDER BY identite_complete", (TRIMESTRIELLE,)):
        if id_locataire and r['id_locataire'] != id_locataire:
            continue
        loc, data = get_quittance_trimestrielle(r['id_locataire'], annee, trimestre)
        if not loc or not data or data['document']['code'] == 'aucun':
            continue
        doc = data['document']
        lignes.append({
            'id_locataire': r['id_locataire'], 'identite_complete': loc['identite_complete'],
            'email_contact': loc['email_contact'], 'consentement_email': loc['consentement_email'],
            'document_paiement': {'code': doc['code'], 'libelle': doc.get('libelle') or data['presentation']['titre'],
                                  'appele': doc['appele'], 'paye': doc['paye']},
        })
    return lignes

def contexte_quittances(aujourdhui, id_locataire=None):
    """Documentation retirée de la version publique."""
    annee, numero = trimestre_propose_a_la_date(aujourdhui)
    return {'periodicites': periodicites_quittance(), 'aide_trimestrielle': AIDE_TRIMESTRIELLE,
            'quittances_trimestre': {'nom': nom_court(annee, numero), 'annee': annee, 'numero': numero,
                                     'lignes': quittances_du_trimestre(annee, numero, id_locataire)}}
