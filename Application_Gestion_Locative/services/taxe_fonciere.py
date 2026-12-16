"""Documentation retirée de la version publique."""
import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

TRAITEMENT_MISE_EN_RECOUVREMENT = 'mise_en_recouvrement'
TRAITEMENT_SUIT_LA_COMPTABILITE = 'suit_la_comptabilite'
TRAITEMENTS_IS = (TRAITEMENT_MISE_EN_RECOUVREMENT, TRAITEMENT_SUIT_LA_COMPTABILITE)

TRAITEMENT_PROPOSE = TRAITEMENT_MISE_EN_RECOUVREMENT

BASE_AVIS_N = 'avis N'
BASE_AVIS_N1 = 'avis N-1'
BASE_ESTIMEE = 'estimee'
BASE_FOURNIE = 'fournie'
BASE_HORS_EXERCICE = 'hors_exercice'
BASE_AUCUN_BIEN = 'aucun_bien'
BASE_A_SERVIR = 'a_servir'

SENS_REINTEGRATION = 'reintegration'
SENS_DEDUCTION = 'deduction'
SENS_NUL = 'nul'

def _date(valeur):
    """Documentation retirée de la version publique."""
    if isinstance(valeur, date):
        return valeur
    if isinstance(valeur, str):
        return date.fromisoformat(valeur)
    raise TypeError('date ou texte ISO attendu, reçu %r' % (valeur,))

def _rang_fin_360(d):
    if d.month == 2 and d.day >= 28:
        return 60
    if d.day == calendar.monthrange(d.year, d.month)[1]:
        return d.month * 30
    return (d.month - 1) * 30 + min(d.day, 30)

def _temps_fin_360(d):
    return 360 * d.year + _rang_fin_360(d)

def _demi_haut(numerateur, denominateur):
    """Documentation retirée de la version publique."""
    return (numerateur + denominateur // 2) // denominateur

def part_de_annee(taxe_centimes, debut, fin, annee):
    """Documentation retirée de la version publique."""
    debut, fin = _date(debut), _date(fin)
    premier, dernier = max(debut, date(annee, 1, 1)), min(fin, date(annee, 12, 31))
    if premier > dernier:
        return 0
    avant = _temps_fin_360(premier - timedelta(days=1)) - 360 * annee
    jusque = _temps_fin_360(dernier) - 360 * annee
    return _demi_haut(taxe_centimes * jusque, 360) - _demi_haut(taxe_centimes * avant, 360)

def _recoupe(debut, fin, annee):
    return max(debut, date(annee, 1, 1)) <= min(fin, date(annee, 12, 31))

def date_de_connaissance(avis):
    """Documentation retirée de la version publique."""
    return _date(avis.get('date_reception') or avis['date_avis'])

def avis_connu_au(avis, jour):
    """Documentation retirée de la version publique."""
    if jour is None:
        return True
    return date_de_connaissance(avis) <= _date(jour)

class _Annee:
    """Documentation retirée de la version publique."""

    def __init__(self, lignes):
        self.lignes = lignes
        self.montant = sum(int(ligne['montant_total_centimes']) for ligne in lignes)
        self.date_avis = max(str(ligne['date_avis']) for ligne in lignes)

    def connue(self, jour):
        return all(avis_connu_au(ligne, jour) for ligne in self.lignes)

def _annee_des_avis(avis, annee):
    lignes = [ligne for ligne in avis if int(ligne['annee']) == annee]
    return _Annee(lignes) if lignes else None

@dataclass(frozen=True)
class Part:
    """Documentation retirée de la version publique."""
    annee: int
    centimes: Optional[int]
    base: str
    date_avis: Optional[str] = None
    annee_avis: Optional[int] = None

@dataclass(frozen=True)
class Retraitement:
    """Documentation retirée de la version publique."""
    traitement: str
    propose: bool
    statut: str
    sens: Optional[str] = None
    montant_centimes: Optional[int] = None
    deduction_centimes: Optional[int] = None
    raison: str = ''
    dates_indicatives: tuple = ()

@dataclass(frozen=True)
class ResultatCharge:
    debut: str
    fin: str
    statut: str
    raison: str
    part_n1: Part
    cap: Part
    correction_centimes: Optional[int]
    charge_centimes: Optional[int]
    charge_r032_centimes: Optional[int]
    base_r032: str
    ecart_resultat_centimes: Optional[int]
    ecart_bilan_centimes: Optional[int]
    retraitement: Retraitement = field(default=None)
    cap_calculee_centimes: Optional[int] = None

    manquants: tuple = ()

def _a_servir(debut, fin, raison, traitement_is, part_n1=None, cap=None, r032=None, base_r032=BASE_A_SERVIR, manquants=()):
    vide = Part(fin.year, None, BASE_A_SERVIR)
    return ResultatCharge(
        debut.isoformat(), fin.isoformat(), 'a_servir', raison, part_n1 or Part(fin.year - 1, None, BASE_A_SERVIR),
        cap or vide, None, None, r032, base_r032, None, None,
        Retraitement(*_traitement(traitement_is), 'a_servir', raison=raison), manquants=tuple(manquants))

def resultat_a_servir(debut, fin, raison, traitement_is=None):
    """Documentation retirée de la version publique."""
    d, f = _date(debut), _date(fin)
    if d > f:
        raise ValueError("l'exercice finit avant de commencer")
    return _a_servir(d, f, raison, traitement_is)

def _traitement(traitement_is):
    """Documentation retirée de la version publique."""
    if traitement_is in (None, ''):
        return TRAITEMENT_PROPOSE, True
    if traitement_is not in TRAITEMENTS_IS:
        raise ValueError('traitement de l\'IS inconnu : %r' % (traitement_is,))
    return traitement_is, False

def _exercice_precedent(debut, debut_precedent=None):
    """Documentation retirée de la version publique."""
    fin = debut - timedelta(days=1)
    if debut_precedent is not None:
        return _date(debut_precedent), fin
    try:
        commence = debut.replace(year=debut.year - 1)
    except ValueError:
        commence = date(debut.year - 1, 2, 28)
    return commence, fin

def _part_et_base(an, debut, fin, annee):
    return Part(annee, part_de_annee(an.montant, debut, fin, annee), BASE_AVIS_N if annee == fin.year else BASE_AVIS_N1,
                an.date_avis, annee)

_RE_DATE_ISO = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2})(?:T(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:\.[0-9]+)?)?)?')

def _date_lisible(valeur):
    """Documentation retirée de la version publique."""
    trouve = _RE_DATE_ISO.fullmatch(str(valeur or '').strip())
    if not trouve:
        return None
    try:
        return date.fromisoformat(trouve.group(1))
    except ValueError:
        return None

def date_de_sortie(bien):
    """Documentation retirée de la version publique."""
    return _date_lisible(bien.get('date_archive')) if bien.get('archive') else None

@dataclass(frozen=True)
class BienManquant:
    """Documentation retirée de la version publique."""
    annee: int
    id_bien: str
    inconnus: tuple = ()
    cause: str = ''

def biens_attendus_pour(annee, biens, ids_annee_precedente=()):
    """Documentation retirée de la version publique."""
    premier = date(annee, 1, 1)
    index = {str(b.get('id_bien') or ''): b for b in (biens or ()) if b.get('id_bien')}

    def sorti_avant(bien):
        sortie = date_de_sortie(bien)
        return sortie is not None and sortie < premier

    attendus = {}
    for ident, bien in index.items():
        acquisition = _date_lisible(bien.get('date_acquisition'))
        if (acquisition is not None and acquisition > premier) or sorti_avant(bien):
            continue
        inconnus = (('acquisition',) if acquisition is None else ()) \
            + (('sortie',) if bien.get('archive') and date_de_sortie(bien) is None else ())
        attendus[ident] = inconnus
    for ident in ids_annee_precedente:
        if ident not in attendus and not (ident in index and sorti_avant(index[ident])):
            attendus[ident] = ()
    return attendus

def _biens_manquants(an, annee, an_precedente, biens):
    """Documentation retirée de la version publique."""
    if an is None or not any(ligne.get('id_bien') for ligne in an.lignes):
        return ()
    anterieurs = [ligne['id_bien'] for ligne in an_precedente.lignes if ligne.get('id_bien')] if an_precedente is not None else []
    attendus = biens_attendus_pour(annee, biens, anterieurs)
    par_la_fiche = biens_attendus_pour(annee, biens, ())
    dans_la_societe = {str(b.get('id_bien')) for b in (biens or ()) if b.get('id_bien')}
    presents = {ligne.get('id_bien') or '' for ligne in an.lignes}

    def cause(ident):
        if biens is None or ident in par_la_fiche:
            return ''
        return 'contradiction' if ident in dans_la_societe else 'societe'

    def inconnus(ident):

        return tuple(x for x in attendus[ident] if not (x == 'acquisition' and ident in anterieurs))
    return tuple(BienManquant(annee, ident, inconnus(ident), cause(ident)) for ident in sorted(attendus) if ident not in presents)

def _aucun_bien_attendu(annee, avis, biens):
    """Documentation retirée de la version publique."""
    if not biens:
        return False
    precedente = _annee_des_avis(avis, annee - 1)
    anterieurs = [ligne['id_bien'] for ligne in precedente.lignes if ligne.get('id_bien')] if precedente is not None else []
    if biens_attendus_pour(annee, biens, anterieurs):
        return False
    entite_d_avant = precedente is not None and any(not ligne.get('id_bien') for ligne in precedente.lignes)
    return not (entite_d_avant and not biens_attendus_pour(annee - 1, biens, ()))

def _jour_fr(jour):
    return '%02d/%02d/%d' % (jour.day, jour.month, jour.year)

@dataclass(frozen=True)
class FicheContredit:
    """Documentation retirée de la version publique."""
    annee: int
    biens: tuple
    taxe_suivante_estimee: bool
    libelles: tuple = ()

    def libelle(self, ident):
        """Documentation retirée de la version publique."""
        return dict(self.libelles).get(ident) or ident

    def message(self):
        details = []
        for ident, champ, jour in self.biens:
            if champ == 'acquisition':
                details.append("%s : date d'acquisition %s (après le 1er janvier %d)" % (self.libelle(ident), _jour_fr(jour), self.annee))
            else:
                details.append("%s : date d'archivage %s (avant le 1er janvier %d)" % (self.libelle(ident), _jour_fr(jour), self.annee))
        texte = ("La fiche des biens contredit l'avis %d saisi pour toute l'entité : elle n'attend aucun bien au 1er janvier %d (%s). "
                 "L'avis est retenu : c'est la pièce de l'administration, alors que la fiche est une saisie qui peut être inexacte."
                 % (self.annee, self.annee, ' ; '.join(details)))
        if self.taxe_suivante_estimee:
            texte += (" La taxe %d, sans avis saisi, est donc estimée sur l'avis %d et non portée à 0 €."
                      % (self.annee + 1, self.annee))
        return texte

def fiches_qui_contredisent_un_avis(avis, biens):
    """Documentation retirée de la version publique."""
    biens = [b for b in (biens or ()) if b.get('id_bien')]
    if not biens:
        return ()
    contradictions = []
    for annee in sorted({int(ligne['annee']) for ligne in avis if not ligne.get('id_bien')}):
        if biens_attendus_pour(annee, biens, ()):
            continue
        premier = date(annee, 1, 1)
        raisons = []
        for bien in sorted(biens, key=lambda b: str(b['id_bien'])):
            acquisition = _date_lisible(bien.get('date_acquisition'))
            if acquisition is not None and acquisition > premier:
                raisons.append((str(bien['id_bien']), 'acquisition', acquisition))
            else:
                raisons.append((str(bien['id_bien']), 'sortie', date_de_sortie(bien)))
        sans_avis_apres = not any(int(ligne['annee']) == annee + 1 for ligne in avis)
        libelles = tuple((str(b['id_bien']), str(b.get('adresse_complete') or '').strip()) for b in biens)
        contradictions.append(FicheContredit(annee, tuple(raisons), sans_avis_apres and not biens_attendus_pour(annee + 1, biens, ()),
                                             libelles))
    return tuple(contradictions)

def _raison_incomplete(annee, manquants):
    """Documentation retirée de la version publique."""
    raison = "avis %d incomplet : il manque l'avis du bien %s" % (annee, ', '.join(m.id_bien for m in manquants))
    sans_acquisition = [m.id_bien for m in manquants if 'acquisition' in m.inconnus]
    sans_sortie = [m.id_bien for m in manquants if 'sortie' in m.inconnus]
    ailleurs = [m.id_bien for m in manquants if m.cause == 'societe']
    contredits = [m.id_bien for m in manquants if m.cause == 'contradiction']
    if sans_acquisition:
        raison += (". La date d'acquisition de %s n'est pas renseignée : si ce bien n'était pas encore à la société au 1er janvier %d, "
                   "renseignez-la sur la fiche du bien ; sinon saisissez son avis" % (', '.join(sans_acquisition), annee))
    if sans_sortie:

        raison += (". %s est archivé sans date lisible : le logiciel ne sait pas s'il était encore à la société au 1er janvier %d ; "
                   "saisissez son avis" % (', '.join(sans_sortie), annee))
    if contredits:
        raison += (". La fiche de %s donne une acquisition après le 1er janvier %d, mais son avis %d a été saisi dans cette société : "
                   "il reste attendu, saisissez son avis" % (', '.join(contredits), annee, annee - 1))
    if sans_acquisition or sans_sortie or contredits:
        raison += ", ou saisissez l'avis %d pour toute l'entité" % annee
    if ailleurs:
        raison += (". %s n'est plus parmi les biens de cette société alors que son avis %d y a été saisi : il ne se saisit plus par "
                   "bien, saisissez l'avis %d pour toute l'entité" % (', '.join(ailleurs), annee - 1, annee))
    return raison

def _debut_de_portion(commence, debut_portion):
    """Documentation retirée de la version publique."""
    if debut_portion is None:
        return commence
    portion = _date(debut_portion)
    if portion > commence:
        raise ValueError("la portion corrigée commence au plus tard au début de l'exercice précédent")
    return portion

STATUT_A_VERIFIER = 'a_verifier'

class _NonFournie:
    """Documentation retirée de la version publique."""
    def __repr__(self):
        return 'NON_FOURNIE'

NON_FOURNIE = _NonFournie()

def _statut(exercice):
    return (exercice.get('statut') or '').strip().lower()

def _periode(exercice):
    return _date(exercice['date_debut']), _date(exercice['date_fin'])

def _du_au(exercice):
    debut, fin = _periode(exercice)
    return 'du %s au %s' % (debut.strftime('%d/%m/%Y'), fin.strftime('%d/%m/%Y'))

def _liste_du_au(exercices):
    return ' et '.join(_du_au(e) for e in sorted(exercices, key=lambda e: (e['date_debut'], e['date_fin'])))

def _chevauche(a, b):
    (da, fa), (db, fb) = _periode(a), _periode(b)
    return da <= fb and fa >= db

def exercices_chevauches(exercice, exercices):
    """Documentation retirée de la version publique."""
    return [o for o in exercices if o is not exercice and _chevauche(exercice, o)]

def hors_chaine(exercice, exercices):
    """Documentation retirée de la version publique."""
    return _statut(exercice) == STATUT_A_VERIFIER and bool(exercices_chevauches(exercice, exercices))

def raison_hors_chaine(exercice, exercices):
    return ("Exercice à vérifier qui chevauche l'exercice %s : il n'est pas calculé. Corrigez-le ou archivez-le dans « Comptes et "
            "exercices »." % _liste_du_au(exercices_chevauches(exercice, exercices)))

@dataclass(frozen=True)
class Chaine:
    """Documentation retirée de la version publique."""
    precedent: Optional[dict] = None
    debut_portion: Optional[date] = None
    cause: str = ''

def chaine_des_exercices(exercices, exercice):
    """Documentation retirée de la version publique."""
    if hors_chaine(exercice, exercices):
        return Chaine(cause=raison_hors_chaine(exercice, exercices))
    retenus = [e for e in exercices if not hors_chaine(e, exercices) and _periode(e)[0] <= _periode(e)[1]]
    exclus = [e for e in exercices if hors_chaine(e, exercices)]

    def pas(debut):
        """Documentation retirée de la version publique."""
        veille = debut - timedelta(days=1)
        retenus_veille = [e for e in retenus if _periode(e)[1] == veille]
        exclus_veille = [e for e in exclus if _periode(e)[1] == veille]
        prefixe = "Cet exercice n'est pas calculé : "
        if len(retenus_veille) == 1:
            return retenus_veille[0], ''
        if len(retenus_veille) > 1:
            return None, (prefixe + "des exercices finissent le %s, la veille du %s : %s. Le logiciel ne sait pas lequel précède. "
                          "Corrigez ou archivez l'un d'eux dans « Comptes et exercices »."
                          % (veille.strftime('%d/%m/%Y'), debut.strftime('%d/%m/%Y'), _liste_du_au(retenus_veille)))
        if exclus_veille:
            seul = len(exclus_veille) == 1
            return None, (prefixe + "%s à vérifier %s, %s, %s le %s, la veille du %s, et le logiciel ne sait pas %s précède. "
                          "Corrigez ou archivez %s dans « Comptes et exercices »."
                          % ("l'exercice" if seul else 'les exercices', _liste_du_au(exclus_veille),
                             'qui chevauche un autre exercice' if seul else "qui chevauchent d'autres exercices",
                             'finit' if seul else 'finissent', veille.strftime('%d/%m/%Y'), debut.strftime('%d/%m/%Y'),
                             "s'il le" if seul else 'lequel le', 'cet exercice' if seul else 'ces exercices'))
        return None, ''

    debut_e, _ = _periode(exercice)
    precedent, cause = pas(debut_e)
    if precedent is None:
        return Chaine(cause=cause)
    debut_e1, fin_e1 = _periode(precedent)
    premier = date(fin_e1.year, 1, 1)
    courant = debut_e1
    while courant > premier:
        maillon, cause = pas(courant)
        if maillon is None:
            if cause:
                return Chaine(precedent, None, cause)
            break
        courant = _periode(maillon)[0]
    portion = max(courant, premier)
    return Chaine(precedent, portion if portion < debut_e1 else None)

def _raison_sans_avis_precedent(avis, annee, biens, avant):
    """Documentation retirée de la version publique."""
    if avant is None and _aucun_bien_attendu(annee - 1, avis, biens):
        return ("l'exercice précédent n'avait aucune base d'estimation à son arrêté (aucun bien n'était détenu au 1er janvier %d, "
                "donc aucune taxe %d) : l'estimation faite alors n'est pas calculable" % (annee - 1, annee - 1))
    return "aucun avis de %d connu à l'arrêté précédent : l'estimation faite alors n'est pas calculable" % (annee - 1)

def _correction(avis, debut, cap_precedente_centimes, connaissance_au_precedent, debut_precedent=None, biens=None, connaissance_au=None,
                debut_portion=NON_FOURNIE):
    """Documentation retirée de la version publique."""
    if cap_precedente_centimes is None and connaissance_au_precedent is None:
        return 0, '', ()
    commence, finie = _exercice_precedent(debut, debut_precedent)
    annee = finie.year
    if debut_portion is NON_FOURNIE:
        if connaissance_au_precedent is not None and commence > date(annee, 1, 1):
            return None, ("chaîne des exercices non fournie : la portion de l'année %d à revaloriser ne peut pas être calculée"
                          % annee), ()
        debut_portion = None
    portion = _debut_de_portion(commence, debut_portion)
    veille = commence - timedelta(days=1)
    cap = None if cap_precedente_centimes is None else int(cap_precedente_centimes)
    an = _annee_des_avis(avis, annee)
    if an is None and _aucun_bien_attendu(annee, avis, biens):

        return (0 if cap is None else -cap), '', ()
    avant = _annee_des_avis(avis, annee - 1)
    if connaissance_au is not None and (an is None or not an.connue(connaissance_au)):

        if avant is None or not avant.connue(connaissance_au):
            if avant is None and _aucun_bien_attendu(annee - 1, avis, biens):
                return None, ("l'avis de %d n'est pas connu à l'arrêté et il n'y a aucune base d'estimation (aucun bien n'était "
                              "détenu au 1er janvier %d)" % (annee, annee - 1)), ()
            return None, ("aucun avis de %d ou %d connu à l'arrêté : la correction de l'estimation précédente n'est pas calculable"
                          % (annee - 1, annee)), ()
        manquants_base = _biens_manquants(avant, annee - 1, _annee_des_avis(avis, annee - 2), biens)
        if manquants_base:
            return None, _raison_incomplete(annee - 1, manquants_base), manquants_base
        exacte = part_de_annee(avant.montant, portion, finie, annee)
        if cap is not None:
            if portion < commence and not avant.connue(connaissance_au_precedent):
                return None, _raison_sans_avis_precedent(avis, annee, biens, avant), ()
            return exacte - cap - part_de_annee(avant.montant, portion, veille, annee), '', ()
        if not avant.connue(connaissance_au_precedent):
            return None, ("aucun avis de %d connu à l'arrêté précédent : l'estimation faite alors n'est pas calculable" % (annee - 1)), ()
        return 0, '', ()
    if an is None:
        return None, "l'avis de %d est absent : la correction de l'estimation précédente n'est pas calculable" % annee, ()
    manquants = _biens_manquants(an, annee, avant, biens)
    if manquants:
        return None, _raison_incomplete(annee, manquants), manquants
    exacte = part_de_annee(an.montant, portion, finie, annee)
    if cap is not None and portion == commence:
        return exacte - cap, '', ()
    if an.connue(connaissance_au_precedent):

        return (0 if cap is None else exacte - cap - part_de_annee(an.montant, portion, veille, annee)), '', ()
    if avant is None or not avant.connue(connaissance_au_precedent):
        return None, _raison_sans_avis_precedent(avis, annee, biens, avant), ()

    manquants_avant = _biens_manquants(avant, annee - 1, _annee_des_avis(avis, annee - 2), biens)
    if manquants_avant:
        return None, _raison_incomplete(annee - 1, manquants_avant), manquants_avant
    if cap is not None:
        return exacte - cap - part_de_annee(avant.montant, portion, veille, annee), '', ()
    return exacte - part_de_annee(avant.montant, portion, finie, annee), '', ()

def _deduction_mise_en_recouvrement(avis, debut, fin):
    """Documentation retirée de la version publique."""
    total, indicatives = 0, []
    for ligne in avis:
        recouvrement = ligne.get('date_mise_en_recouvrement')
        if recouvrement:
            if debut <= _date(recouvrement) <= fin:
                total += int(ligne['montant_total_centimes'])
        elif int(ligne['annee']) >= fin.year - 1 and _date(ligne['date_avis']) <= fin:
            indicatives.append((int(ligne['annee']), str(ligne['date_avis'])))
    return total, tuple(sorted(indicatives))

def _retraitement(avis, debut, fin, traitement_is, charge):
    traitement, propose = _traitement(traitement_is)
    if traitement == TRAITEMENT_SUIT_LA_COMPTABILITE:
        return Retraitement(traitement, propose, 'valeur', SENS_NUL, 0, None)
    deduction, indicatives = _deduction_mise_en_recouvrement(avis, debut, fin)
    if indicatives:
        return Retraitement(traitement, propose, 'a_servir', raison="date de mise en recouvrement à saisir (la date d'avis est indicative)",
                            dates_indicatives=indicatives)
    ecart = deduction - charge
    sens = SENS_NUL if ecart == 0 else (SENS_REINTEGRATION if ecart < 0 else SENS_DEDUCTION)
    return Retraitement(traitement, propose, 'valeur', sens, abs(ecart), deduction)

def charge_taxe_fonciere(debut, fin, avis, connaissance_au, traitement_is, cap_precedente_centimes=None,
                         connaissance_au_precedent=None, cap_passee_centimes=None, debut_precedent=None, biens=None,
                         debut_portion=NON_FOURNIE):
    """Documentation retirée de la version publique."""
    d, f = _date(debut), _date(fin)
    if d > f:
        raise ValueError("l'exercice finit avant de commencer")
    avis = list(avis)
    n = f.year
    if d < date(n - 1, 1, 1):
        return _a_servir(d, f, "exercice de plus de deux années civiles : la répartition n'est pas définie", traitement_is)
    an_n1, an_n = _annee_des_avis(avis, n - 1), _annee_des_avis(avis, n)
    n1_connue = an_n1 is not None and an_n1.connue(connaissance_au)
    n_connue = an_n is not None and an_n.connue(connaissance_au)

    n1_nulle = an_n1 is None and _aucun_bien_attendu(n - 1, avis, biens)
    n_nulle = an_n is None and _aucun_bien_attendu(n, avis, biens)

    n1_portee = _recoupe(d, f, n - 1) and not n1_nulle
    n1_base = n1_connue and not n_connue and not n_nulle

    if n1_portee and not n1_connue:
        raison = ("avis %d absent" % (n - 1)) if an_n1 is None else ("avis %d pas encore connu à l'arrêté" % (n - 1))
        return _a_servir(d, f, raison, traitement_is)
    if n1_portee or n1_base:
        manquants_n1 = _biens_manquants(an_n1, n - 1, _annee_des_avis(avis, n - 2), biens)
        if manquants_n1:
            return _a_servir(d, f, _raison_incomplete(n - 1, manquants_n1), traitement_is, manquants=manquants_n1)
    if not _recoupe(d, f, n - 1):
        part_n1 = Part(n - 1, 0, BASE_HORS_EXERCICE)
    elif n1_nulle:
        part_n1 = Part(n - 1, 0, BASE_AUCUN_BIEN)
    else:
        part_n1 = _part_et_base(an_n1, d, f, n - 1)

    manquants = _biens_manquants(an_n, n, an_n1, biens) if n_connue else ()
    if manquants:
        return _a_servir(d, f, _raison_incomplete(n, manquants), traitement_is, part_n1, manquants=manquants)

    if n_connue:
        calculee = _part_et_base(an_n, d, f, n)
    elif n_nulle:
        calculee = Part(n, 0, BASE_AUCUN_BIEN)
    elif n1_connue:
        calculee = Part(n, part_de_annee(an_n1.montant, d, f, n), BASE_ESTIMEE, an_n1.date_avis, n - 1)
    else:
        calculee = None
    if cap_passee_centimes is not None:
        cap = Part(n, int(cap_passee_centimes), BASE_FOURNIE)
    elif calculee is not None:
        cap = calculee
    else:
        return _a_servir(d, f, "aucun avis connu pour estimer la charge à payer", traitement_is, part_n1)

    if n_connue:
        r032, base_r032 = an_n.montant, BASE_AVIS_N
    elif n_nulle:
        r032, base_r032 = 0, BASE_AUCUN_BIEN
    elif n1_connue:
        r032, base_r032 = an_n1.montant, BASE_ESTIMEE
    else:
        r032, base_r032 = None, BASE_A_SERVIR

    correction, raison, manquants = _correction(avis, d, cap_precedente_centimes, connaissance_au_precedent, debut_precedent, biens, connaissance_au,
                                                debut_portion)
    if correction is None:
        return _a_servir(d, f, raison, traitement_is, part_n1, cap, r032, base_r032, manquants)

    charge = part_n1.centimes + cap.centimes + correction
    return ResultatCharge(
        d.isoformat(), f.isoformat(), 'valeur', '', part_n1, cap, correction, charge, r032, base_r032,
        None if r032 is None else charge - r032,
        None if r032 is None else r032 - cap.centimes,
        _retraitement(avis, d, f, traitement_is, charge),
        None if calculee is None else calculee.centimes)
