"""Documentation retirée de la version publique."""
from datetime import date

from dateutil.relativedelta import relativedelta

from db import loyers as _loyers
from db import core as _core

class MajorationDGIncalculable(ValueError):
    """Documentation retirée de la version publique."""

def mention_majoration_a_verifier(nb_mois):
    """Documentation retirée de la version publique."""
    return ("Majoration à vérifier : la retenue enregistrée couvre tout le dépôt sans être "
            f"ventilée ({nb_mois} période(s) mensuelle(s) commencée(s)).")

REGIMES_HORS_LOI_89 = ('Commercial 3-6-9', 'Précaire')

def mention_hors_loi_89():
    """Documentation retirée de la version publique."""
    return "Majoration de l'art. 22 non applicable (bail commercial ou précaire)"

def _regime_hors_loi_89(id_locataire):
    """Documentation retirée de la version publique."""
    ligne = _core.fetchone(
        "SELECT b.regime_location AS regime FROM locataires l "
        "JOIN biens b ON b.id_bien = l.id_bien_affecte WHERE l.id_locataire = ?",
        (id_locataire,))
    return bool(ligne) and (ligne['regime'] or '').strip() in REGIMES_HORS_LOI_89

def _aujourdhui():
    """Documentation retirée de la version publique."""
    return date.today()

def _fr(jour):
    return jour.strftime('%d/%m/%Y')

def _date_iso(valeur):
    """Documentation retirée de la version publique."""
    if isinstance(valeur, date):
        return valeur
    try:
        return date.fromisoformat(str(valeur or '').strip()[:10])
    except (ValueError, TypeError):
        return None

def _calc_date_limite_dg(date_remise_cles_str, presence_degradations):
    """Documentation retirée de la version publique."""
    if not date_remise_cles_str:
        return None
    try:
        d = date.fromisoformat(str(date_remise_cles_str)[:10])
        delai = 2 if presence_degradations else 1
        return d + relativedelta(months=delai)
    except (ValueError, TypeError):
        return None

def _qualifier_solde_dg_a_echeance(id_locataire, rest, depot_locataire, date_limite):
    """Documentation retirée de la version publique."""
    try:
        depot = max(int(depot_locataire or 0),
                    int((rest or {}).get('montant_dg') or 0),
                    int((rest or {}).get('depot_initial') or 0))
        retenues_detail = sum(int((rest or {}).get(cle) or 0) for cle in (
            'retenue_loyers', 'retenue_degradations', 'retenue_nettoyage', 'retenue_autres'))
        retenues_globales = int((rest or {}).get('deductions') or 0)
    except (TypeError, ValueError):
        return 'a_verifier'
    if depot <= 0:
        return 'aucun'
    if not rest:
        return 'du'
    if max(retenues_detail, retenues_globales) < depot:
        return 'du'

    retenue_edl = sum(int(rest.get(cle) or 0) for cle in (
        'retenue_degradations', 'retenue_nettoyage', 'retenue_autres'))
    if retenue_edl >= depot or (
            retenues_globales >= depot and bool(rest.get('presence_degradations'))):
        return 'aucun'
    if not date_limite:
        return 'a_verifier'

    retenue_loyers = int(rest.get('retenue_loyers') or 0)
    if retenue_loyers >= depot:
        from db.loyers import calculer_solde_chaine_independant
        dette = calculer_solde_chaine_independant(
            id_locataire, avant_mois=date_limite.strftime('%Y-%m'))
        if dette is not None and dette >= depot:
            return 'aucun'
    return 'a_verifier'

def _net_restant_du(rest, depot_locataire):
    """Documentation retirée de la version publique."""
    stocke = (rest or {}).get('montant_restitue')
    if stocke is not None:
        return max(0, int(stocke))
    depot = int((rest or {}).get('montant_dg') or 0) \
        or int((rest or {}).get('depot_initial') or 0) \
        or int(depot_locataire or 0)
    retenues_detail = sum(int((rest or {}).get(cle) or 0) for cle in (
        'retenue_loyers', 'retenue_degradations', 'retenue_nettoyage', 'retenue_autres'))
    retenues_globales = int((rest or {}).get('deductions') or 0)
    return max(0, depot - max(retenues_detail, retenues_globales))

def _net_restant_du_sur(rest, depot_locataire):
    """Documentation retirée de la version publique."""
    try:
        return _net_restant_du(rest, depot_locataire)
    except (TypeError, ValueError):
        return 0

def calculer_majoration_dg(id_locataire, rest, depot_locataire, aujourdhui=None):
    """Documentation retirée de la version publique."""
    aujourdhui = aujourdhui or _aujourdhui()
    rest = rest or None
    d_cles = _date_iso(rest.get('date_remise_cles')) if rest else None
    d_rest = _date_iso(rest.get('date_restitution')) if rest else None
    statut = (rest or {}).get('statut')

    if _regime_hors_loi_89(id_locataire):
        net = _net_restant_du_sur(rest, depot_locataire)
        return {
            'qualification': 'hors_loi_89',
            'date_limite': None,
            'date_fin': None,
            'assiette': 0,
            'nb_mois': 0,
            'majoration': 0,
            'net_restant_du': net,
            'total_a_restituer': net,
            'repli_restitue_sans_date': False,
        }

    if statut == 'Restitué' and d_cles and d_rest and d_rest < d_cles:
        raise MajorationDGIncalculable(
            f"La date de restitution ({_fr(d_rest)}) est antérieure à la remise des clés "
            f"({_fr(d_cles)}) : vérifiez les deux dates.")
    if statut == 'Restitué' and d_rest and d_rest > aujourdhui:
        raise MajorationDGIncalculable(
            f"La date de restitution ({_fr(d_rest)}) est postérieure à aujourd'hui "
            f"({_fr(aujourdhui)}) alors que le dépôt est marqué « Restitué » : corrigez la "
            "date, ou repassez le dossier en « En cours » si la restitution est prévue.")

    date_limite = _calc_date_limite_dg(
        (rest or {}).get('date_remise_cles'), (rest or {}).get('presence_degradations'))
    qualification = _qualifier_solde_dg_a_echeance(
        id_locataire, rest, depot_locataire, date_limite)
    net = _net_restant_du_sur(rest, depot_locataire)

    resultat = {
        'qualification': qualification,
        'date_limite': date_limite,
        'date_fin': None,
        'assiette': 0,
        'nb_mois': 0,
        'majoration': 0,
        'net_restant_du': net,
        'total_a_restituer': net,
        'repli_restitue_sans_date': False,
    }
    if not (rest and (rest.get('date_remise_cles') or '') != ''
            and qualification in ('du', 'a_verifier')):
        return resultat
    if d_cles is None:
        if qualification == 'a_verifier':
            return resultat
        raise MajorationDGIncalculable(
            f"Date de remise des clés invalide pour {id_locataire} : corrigez-la dans la "
            "restitution du dépôt de garantie.")

    date_fin = aujourdhui
    if statut == 'Restitué':
        if d_rest:
            date_fin = d_rest
        elif qualification == 'du':
            resultat['repli_restitue_sans_date'] = True
    resultat['date_fin'] = date_fin

    nb_mois = _loyers.compter_periodes_retard_dg(
        d_cles, date_fin, not bool(rest.get('presence_degradations')))
    resultat['nb_mois'] = nb_mois
    if nb_mois <= 0 or qualification == 'a_verifier':

        return resultat

    assiette = _loyers._get_loyer_hc_locataire(id_locataire, d_cles)
    if assiette is None or int(assiette) <= 0:
        raise MajorationDGIncalculable(
            f"Loyer en principal introuvable pour {id_locataire} : renseignez le loyer HC "
            "du bail sur la fiche du locataire.")
    assiette = int(assiette)
    resultat['assiette'] = assiette

    resultat['majoration'] = (assiette * nb_mois + 5) // 10
    resultat['total_a_restituer'] = net + resultat['majoration']
    return resultat

_LIBELLES_RETENUES = (
    ('retenue_loyers', 'loyers et charges impayés'),
    ('retenue_degradations', 'dégradations'),
    ('retenue_nettoyage', 'remise en état / nettoyage'),
    ('retenue_autres', 'autres'),
)

def _non_certifiable(raison, apercu_consultable=True):
    """Documentation retirée de la version publique."""
    return {'certifiable': False, 'raison': raison, 'apercu_consultable': apercu_consultable,
            'projet': 'Projet : restitution non certifiable (' + raison + ')'}

def _date_apres_aujourdhui(texte, aujourdhui=None):
    """Documentation retirée de la version publique."""
    try:
        return date.fromisoformat(str(texte).strip()[:10]) > (aujourdhui or date.today())
    except ValueError:
        return False

def preparer_attestation_restitution(rest, depot_fiche=0, aujourdhui=None):
    """Documentation retirée de la version publique."""
    if not rest:
        return {'certifiable': False, 'raison': "aucune restitution n'est enregistrée",
                'projet': 'Projet : restitution non encore effectuée'}
    statut = rest.get('statut')
    if statut == 'Litige':
        return {'certifiable': False, 'raison': 'la restitution est en litige',
                'projet': 'Projet : restitution en litige'}
    if statut != 'Restitué':
        return {'certifiable': False, 'raison': "la restitution n'est pas encore effectuée",
                'projet': 'Projet : restitution non encore effectuée'}
    try:
        depot = int(rest.get('montant_dg') or 0) or int(rest.get('depot_initial') or 0)
        restitue = int(rest.get('montant_restitue') or 0)
        deductions = int(rest.get('deductions') or 0)
        retenues = [(int(rest.get(cle) or 0), libelle) for cle, libelle in _LIBELLES_RETENUES]
    except (TypeError, ValueError):
        return _non_certifiable("les montants enregistrés sont illisibles", apercu_consultable=False)
    somme_retenues = sum(m for m, _ in retenues)
    deduction = deductions if deductions > 0 else somme_retenues
    if not (rest.get('date_restitution') or '').strip():
        return _non_certifiable("la date de restitution n'est pas renseignée")
    if _date_apres_aujourdhui(rest['date_restitution'], aujourdhui):
        return _non_certifiable("la date de restitution est postérieure à aujourd'hui")
    if depot <= 0:
        return _non_certifiable("le dépôt de garantie enregistré est nul")
    if deduction >= depot:

        return _non_certifiable("les sommes retenues atteignent ou dépassent le dépôt de garantie : "
                                "aucune somme n'est restituée")
    if max(0, depot - deduction) != restitue:
        return _non_certifiable(
            "le dépôt, la déduction et le montant restitué enregistrés ne concordent pas")
    motif = (rest.get('motif_deductions') or '').strip()
    if not motif and deduction > 0:
        motif = ', '.join(libelle for m, libelle in retenues if m > 0)
    return {'certifiable': True, 'projet': None, 'raison': None,
            'montant_restitue': restitue, 'depot': depot, 'deduction': deduction,
            'motif': motif, 'date_restitution': _date_fr(rest['date_restitution'])}

def _date_fr(texte):
    """Documentation retirée de la version publique."""
    try:
        return date.fromisoformat(str(texte).strip()[:10]).strftime('%d/%m/%Y')
    except ValueError:
        return str(texte).strip()
