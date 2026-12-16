"""Documentation retirée de la version publique."""
import json
import re
import sqlite3
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

MIGRATION_CONTRATS_ID = '20261025_contrats_indexation_commerciale'
MIGRATION_SERIES_ID = '20261025_series_ilc_verifiees'

TYPES_INDEXATION = {
    'echelle_mobile': 'Échelle mobile (indexation annuelle)',
    'triennale_L145-38': 'Révision triennale (article L145-38)',
}
INDICES = ('ILC', 'ILAT')
TRIMESTRES = ('T1', 'T2', 'T3', 'T4')
UNITES = {'mois': 'Par mois', 'trimestre': 'Par trimestre', 'an': 'Par an'}
STATUTS_PME = ('oui', 'non', 'inconnu')
LIBELLES_PME = {'oui': 'Oui, PME', 'non': 'Non, pas une PME', 'inconnu': 'Inconnu'}

FENETRE_PME = ((2022, 2), (2024, 1))

SOURCE_SERIE_ILC = 'https://www.insee.fr/fr/statistiques/serie/001532540'

MOTIF_REFUS_REVISION = ("Révision d'un bail commercial : selon la clause du bail (calcul en cours de refonte). "
                        "Un loyer convenu autrement se fixe par un avenant signé.")
MESSAGE_BAIL_COMMERCIAL = "Bail commercial : calcul de la clause d'indexation au sous-lot c2"
MOTIF_TRIENNALE_PME = ('Révision triennale : statut PME à préciser à la demande de révision '
                       '(loi 2022-1158, art. 14)')
MOTIF_TRIENNALE_HORS_FENETRE = 'La période de la révision ne couvre aucun trimestre de la fenêtre (2T2022 à 1T2024)'
MOTIF_LETTRE_BLOQUEE = 'Lettre commerciale disponible au sous-lot e'
PASTILLE_REFERENCES = 'Références du bail à compléter'
PASTILLE_CALCUL = 'Calcul de la clause : bientôt disponible'
MOTIF_REFERENCES = 'Références du bail commercial à compléter'
MOTIF_CALCUL = 'Calcul de la clause : sous-lot c2'

GRAINE_ILC = (
    ('T1', 2019, '114.64', None, None), ('T1', 2020, '116.23', '2020-06-30', '165'),
    ('T1', 2021, '116.73', None, None), ('T1', 2022, '120.61', None, None),
    ('T1', 2023, '128.68', None, None), ('T1', 2024, '134.58', None, None),
    ('T1', 2025, '135.87', '2025-06-24', '160'), ('T1', 2026, '135.26', '2026-06-24', '154'),
    ('T4', 2018, '114.06', None, None), ('T4', 2019, '116.16', None, None),
    ('T4', 2020, '115.79', None, None), ('T4', 2021, '118.59', None, None),
    ('T4', 2022, '126.05', None, None), ('T4', 2023, '132.63', None, None),
    ('T4', 2024, '135.30', None, None), ('T4', 2025, '134.62', None, None),
    ('T2', 2026, '137.16', '2026-09-23', '227'),
)

_FIN_TRIMESTRE = {'T1': (3, 31), 'T2': (6, 30), 'T3': (9, 30), 'T4': (12, 31)}

class ReferencesInvalides(ValueError):
    """Documentation retirée de la version publique."""

class RefusRevisionCommerciale(ValueError):
    """Documentation retirée de la version publique."""

class IndiceRefuse(ValueError):
    """Documentation retirée de la version publique."""

def migrer_contrats_indexation_commerciale(conn):
    """Documentation retirée de la version publique."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS contrats_indexation_commerciale (
            id_locataire            TEXT PRIMARY KEY REFERENCES locataires(id_locataire),
            type_indexation         TEXT NOT NULL CHECK (type_indexation IN ('echelle_mobile', 'triennale_L145-38')),
            indice                  TEXT NOT NULL CHECK (indice IN ('ILC', 'ILAT')),
            trimestre               TEXT NOT NULL CHECK (trimestre IN ('T1', 'T2', 'T3', 'T4')),
            base_trimestre          TEXT NOT NULL CHECK (base_trimestre IN ('T1', 'T2', 'T3', 'T4')),
            base_annee              INTEGER NOT NULL,
            base_valeur             TEXT NOT NULL,
            jour_indexation         INTEGER,
            mois_indexation         INTEGER,
            de_plein_droit          INTEGER,
            unite_loyer             TEXT NOT NULL CHECK (unite_loyer IN ('mois', 'trimestre', 'an')),
            loyer_base              INTEGER NOT NULL,
            plafond_contractuel_pct TEXT,
            clause_hausse_seule     INTEGER NOT NULL DEFAULT 0,
            reference_bail          TEXT NOT NULL DEFAULT '',
            modifie_le              TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pme_preneur_echeances (
            id_locataire  TEXT NOT NULL REFERENCES locataires(id_locataire),
            date_echeance TEXT NOT NULL,
            statut        TEXT NOT NULL DEFAULT 'inconnu' CHECK (statut IN ('oui', 'non', 'inconnu')),
            id_document   TEXT REFERENCES documents(id_document),
            note          TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (id_locataire, date_echeance)
        )
    """)

def migrer_series_ilc_verifiees(conn):
    """Documentation retirée de la version publique."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS series_ilc_verifiees (
            indice    TEXT NOT NULL CHECK (indice IN ('ILC', 'ILAT')),
            trimestre TEXT NOT NULL CHECK (trimestre IN ('T1', 'T2', 'T3', 'T4')),
            annee     INTEGER NOT NULL,
            valeur    TEXT NOT NULL,
            publie_le TEXT,
            numero_ir TEXT,
            source    TEXT NOT NULL,
            verifie   INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (indice, trimestre, annee)
        )
    """)
    for trimestre, annee, valeur, publie_le, numero_ir in GRAINE_ILC:
        conn.execute("INSERT OR IGNORE INTO series_ilc_verifiees "
                     "(indice, trimestre, annee, valeur, publie_le, numero_ir, source, verifie) "
                     "VALUES ('ILC', ?, ?, ?, ?, ?, ?, 1)",
                     (trimestre, annee, valeur, publie_le, numero_ir, SOURCE_SERIE_ILC))

def _decimal_exact(texte, nom, decimales=2):
    """Documentation retirée de la version publique."""
    brut = str(texte if texte is not None else '').strip().replace(' ', '').replace(' ', '').replace(',', '.')
    if not re.fullmatch(r'\d+(\.\d+)?', brut):
        raise ValueError(f'{nom} : valeur illisible.')
    try:
        valeur = Decimal(brut)
    except InvalidOperation:
        raise ValueError(f'{nom} : valeur illisible.') from None
    if not valeur.is_finite() or valeur <= 0:
        raise ValueError(f'{nom} : doit être un nombre positif.')
    if valeur.as_tuple().exponent < -decimales:
        raise ValueError(f'{nom} : au plus {decimales} décimales.')
    return valeur

def _texte_decimal(valeur):
    """Documentation retirée de la version publique."""
    return format(valeur, 'f')

def numero_trimestre(trimestre):
    return int(str(trimestre)[1])

def cle_indice(indice, trimestre, annee):
    """Documentation retirée de la version publique."""
    return f'{indice}-{trimestre}-{annee}'

def _journaliser(conn, type_action, entite_type, entite_id, description, avant='', apres='', ip=''):
    """Documentation retirée de la version publique."""
    conn.execute("INSERT INTO journal_audit (type_action, entite_type, entite_id, description, detail_avant, "
                 "detail_apres, ip_source, est_automatique) VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                 (type_action, entite_type, str(entite_id), description, str(avant)[:5000], str(apres)[:5000], ip))

def lire_serie(conn, indice=None):
    """Documentation retirée de la version publique."""
    requete = ("SELECT indice, trimestre, annee, valeur, publie_le, numero_ir, source, verifie "
               "FROM series_ilc_verifiees")
    params = ()
    if indice:
        requete += " WHERE indice=?"
        params = (indice,)
    requete += " ORDER BY indice, annee DESC, trimestre DESC"
    return [dict(zip(('indice', 'trimestre', 'annee', 'valeur', 'publie_le', 'numero_ir', 'source', 'verifie'), r))
            for r in conn.execute(requete, params).fetchall()]

def enregistrer_indice_verifie(conn, form, ip='', aujourd_hui=None):
    """Documentation retirée de la version publique."""
    jour = aujourd_hui or date.today()
    if form.get('verifie') != '1':
        raise IndiceRefuse("Indice refusé : confirmez que vous avez vérifié la valeur et la publication auprès de l'INSEE.")
    indice = (form.get('indice') or '').strip().upper()
    trimestre = (form.get('trimestre') or '').strip().upper()
    if indice not in INDICES:
        raise IndiceRefuse('Indice refusé : choisissez ILC ou ILAT.')
    if trimestre not in TRIMESTRES:
        raise IndiceRefuse('Indice refusé : choisissez le trimestre (T1 à T4).')
    try:
        annee = int(str(form.get('annee') or '').strip())
    except ValueError:
        raise IndiceRefuse('Indice refusé : année illisible.') from None
    if not 2000 <= annee <= jour.year:
        raise IndiceRefuse(f'Indice refusé : l\'année doit être comprise entre 2000 et {jour.year}.')
    try:
        valeur = _decimal_exact(form.get('valeur'), 'Valeur')
    except ValueError as exc:
        raise IndiceRefuse(f'Indice refusé : {exc}') from None
    try:
        publication = date.fromisoformat(str(form.get('publie_le') or '').strip())
    except ValueError:
        raise IndiceRefuse('Indice refusé : la date de publication INSEE est obligatoire.') from None
    if publication > jour:
        raise IndiceRefuse('Indice refusé : la date de publication ne peut pas être future.')
    if (publication.year, publication.month) <= (annee, numero_trimestre(trimestre) * 3):
        raise IndiceRefuse('Indice refusé : un indice n\'est publié qu\'après la fin de son trimestre.')
    source = (form.get('source') or '').strip()
    adresse = urlparse(source)
    if adresse.scheme != 'https' or adresse.hostname not in ('www.insee.fr', 'insee.fr'):
        raise IndiceRefuse('Indice refusé : le lien de la publication INSEE (https://www.insee.fr/…) est obligatoire.')
    try:
        conn.execute("INSERT INTO series_ilc_verifiees (indice, trimestre, annee, valeur, publie_le, numero_ir, "
                     "source, verifie) VALUES (?, ?, ?, ?, ?, NULL, ?, 1)",
                     (indice, trimestre, annee, _texte_decimal(valeur), publication.isoformat(), source))
    except sqlite3.IntegrityError:
        raise IndiceRefuse(f'Indice refusé : {cle_indice(indice, trimestre, annee)} est déjà vérifié ; '
                           'une correction se fait par l\'outil de preuve.') from None
    _journaliser(conn, 'indice_commercial_verifie', 'indice_ilc', cle_indice(indice, trimestre, annee),
                 f'Indice {indice} {trimestre}-{annee} saisi : {valeur} (publication INSEE du '
                 f'{publication.isoformat()}).', '', f'{valeur} ({publication.isoformat()}, {source})', ip)
    return cle_indice(indice, trimestre, annee)

CHAMPS_REFERENCES = ('type_indexation', 'indice', 'trimestre', 'base_trimestre', 'base_annee', 'base_valeur',
                     'jour_indexation', 'mois_indexation', 'de_plein_droit', 'unite_loyer', 'loyer_base',
                     'plafond_contractuel_pct', 'clause_hausse_seule', 'reference_bail')

def lire_references(conn, id_locataire):
    """Documentation retirée de la version publique."""
    curseur = conn.execute("SELECT * FROM contrats_indexation_commerciale WHERE id_locataire=?", (id_locataire,))
    colonnes = [c[0] for c in curseur.description]
    ligne = curseur.fetchone()
    return None if ligne is None else dict(zip(colonnes, tuple(ligne)))

def _oui_non(valeur, nom, obligatoire=True):
    brut = (valeur or '').strip()
    if brut in ('1', 'oui'):
        return 1
    if brut in ('0', 'non'):
        return 0
    if obligatoire:
        raise ReferencesInvalides(f'{nom} : choisissez oui ou non.')
    return None

def valider_references(form, aujourd_hui=None):
    """Documentation retirée de la version publique."""
    jour = aujourd_hui or date.today()
    type_indexation = (form.get('type_indexation') or '').strip()
    if type_indexation not in TYPES_INDEXATION:
        raise ReferencesInvalides('Type d\'indexation : choisissez dans la liste.')
    indice = (form.get('indice') or '').strip().upper()
    if indice not in INDICES:
        raise ReferencesInvalides('Indice : choisissez ILC ou ILAT.')
    trimestre = (form.get('trimestre') or '').strip().upper()
    if trimestre not in TRIMESTRES:
        raise ReferencesInvalides('Trimestre de l\'indice : choisissez T1 à T4.')
    base_trimestre = (form.get('base_trimestre') or '').strip().upper()
    if base_trimestre not in TRIMESTRES:
        raise ReferencesInvalides('Indice de base : choisissez son trimestre (T1 à T4).')
    try:
        base_annee = int(str(form.get('base_annee') or '').strip())
    except ValueError:
        raise ReferencesInvalides('Indice de base : année illisible.') from None
    if not 1990 <= base_annee <= jour.year:
        raise ReferencesInvalides(f'Indice de base : l\'année doit être comprise entre 1990 et {jour.year}.')
    try:
        base_valeur = _decimal_exact(form.get('base_valeur'), 'Indice de base')
    except ValueError as exc:
        raise ReferencesInvalides(str(exc)) from None

    jour_indexation = mois_indexation = de_plein_droit = None
    if type_indexation == 'echelle_mobile':
        try:
            jour_indexation = int(str(form.get('jour_indexation') or '').strip())
            mois_indexation = int(str(form.get('mois_indexation') or '').strip())
        except ValueError:
            raise ReferencesInvalides('Date d\'indexation annuelle : choisissez le jour et le mois.') from None
        if (jour_indexation, mois_indexation) == (29, 2):
            raise ReferencesInvalides('Date d\'indexation annuelle : le 29/02 n\'existe pas chaque année ; '
                                      'choisissez le 28/02 ou le 01/03.')
        try:
            date(2025, mois_indexation, jour_indexation)
        except ValueError:
            raise ReferencesInvalides(f'Date d\'indexation annuelle : le {jour_indexation:02d}/{mois_indexation:02d} '
                                      'n\'est pas une date valide.') from None
        de_plein_droit = _oui_non(form.get('de_plein_droit'), 'De plein droit')

    unite = (form.get('unite_loyer') or '').strip()
    if unite not in UNITES:
        raise ReferencesInvalides('Unité du loyer de base : choisissez mois, trimestre ou an.')
    from helpers import euros_to_cents_ou_none
    loyer = euros_to_cents_ou_none(form.get('loyer_base'))
    if loyer is None or loyer <= 0:
        raise ReferencesInvalides('Loyer de base HT : saisissez un montant positif.')

    plafond = (form.get('plafond_contractuel_pct') or '').strip()
    plafond_texte = None
    if plafond:
        try:
            valeur_plafond = _decimal_exact(plafond, 'Plafond contractuel de hausse')
        except ValueError as exc:
            raise ReferencesInvalides(str(exc)) from None
        if valeur_plafond > 100:
            raise ReferencesInvalides('Plafond contractuel de hausse : un pourcentage de 100 au plus.')
        plafond_texte = _texte_decimal(valeur_plafond)
    hausse_seule = _oui_non(form.get('clause_hausse_seule'), 'Clause à la hausse seule', obligatoire=False) or 0
    reference = (form.get('reference_bail') or '').strip()
    if len(reference) > 500:
        raise ReferencesInvalides('Référence du bail : 500 caractères au plus.')
    return {
        'type_indexation': type_indexation, 'indice': indice, 'trimestre': trimestre,
        'base_trimestre': base_trimestre, 'base_annee': base_annee, 'base_valeur': _texte_decimal(base_valeur),
        'jour_indexation': jour_indexation, 'mois_indexation': mois_indexation, 'de_plein_droit': de_plein_droit,
        'unite_loyer': unite, 'loyer_base': loyer, 'plafond_contractuel_pct': plafond_texte,
        'clause_hausse_seule': hausse_seule, 'reference_bail': reference,
    }

def champs_formulaire(references=None, form=None):
    """Documentation retirée de la version publique."""
    if form is not None:
        return {c: (form.get(c) or '').strip() for c in CHAMPS_REFERENCES}
    if not references:
        return {c: '' for c in CHAMPS_REFERENCES}
    champs = {c: ('' if references.get(c) is None else str(references[c])) for c in CHAMPS_REFERENCES}
    champs['base_valeur'] = champs['base_valeur'].replace('.', ',')
    champs['plafond_contractuel_pct'] = champs['plafond_contractuel_pct'].replace('.', ',')
    centimes = int(references['loyer_base'])
    champs['loyer_base'] = f'{centimes // 100:,}'.replace(',', ' ') + f',{centimes % 100:02d}'
    return champs

def enregistrer_references(conn, id_locataire, valeurs, ip='', aujourd_hui=None):
    """Documentation retirée de la version publique."""
    avant = lire_references(conn, id_locataire)
    colonnes = list(CHAMPS_REFERENCES)
    jour = (aujourd_hui or date.today()).isoformat()
    conn.execute(
        "INSERT INTO contrats_indexation_commerciale (id_locataire, " + ', '.join(colonnes) + ", modifie_le) "
        "VALUES (?, " + ', '.join('?' for _ in colonnes) + ", ?) "
        "ON CONFLICT(id_locataire) DO UPDATE SET " + ', '.join(f'{c}=excluded.{c}' for c in colonnes)
        + ", modifie_le=excluded.modifie_le",
        (id_locataire, *[valeurs[c] for c in colonnes], jour))
    _journaliser(conn, 'references_indexation_commerciale', 'locataire', id_locataire,
                 'Références du bail commercial enregistrées (indexation).',
                 json.dumps(avant, ensure_ascii=False, sort_keys=True) if avant else '',
                 json.dumps({c: valeurs[c] for c in colonnes}, ensure_ascii=False, sort_keys=True), ip)

def indice_nouveau_pour(echeance, trimestre):
    """Documentation retirée de la version publique."""
    mois, quantieme = _FIN_TRIMESTRE[trimestre]
    annee = echeance.year if date(echeance.year, mois, quantieme) <= echeance else echeance.year - 1
    return annee, numero_trimestre(trimestre)

def _rang(annee, trimestre_num):
    """Documentation retirée de la version publique."""
    return annee * 4 + trimestre_num - 1

def intervalle_touche_la_fenetre(nouvel):
    """Documentation retirée de la version publique."""
    n = _rang(*nouvel)
    return _rang(*FENETRE_PME[0]) <= n <= _rang(*FENETRE_PME[1]) + 4

def triennale_pme_a_preciser(references):
    """Documentation retirée de la version publique."""
    if not references or references.get('type_indexation') != 'triennale_L145-38':
        return False
    return (int(references['base_annee']), numero_trimestre(references['base_trimestre'])) <= FENETRE_PME[1]

def motif_triennale(references):
    """Documentation retirée de la version publique."""
    if not references or references.get('type_indexation') != 'triennale_L145-38':
        return ''
    return MOTIF_TRIENNALE_PME if triennale_pme_a_preciser(references) else MOTIF_TRIENNALE_HORS_FENETRE

def echeances_fenetre_pme(references):
    """Documentation retirée de la version publique."""
    if not references or references.get('type_indexation') != 'echelle_mobile':
        return []
    jour, mois = references.get('jour_indexation'), references.get('mois_indexation')
    trimestre = references.get('trimestre')
    if not jour or not mois or trimestre not in TRIMESTRES:
        return []
    base = (int(references['base_annee']), numero_trimestre(references['base_trimestre']))
    resultat = []
    for annee in range(FENETRE_PME[0][0] - 1, FENETRE_PME[1][0] + 3):
        try:
            echeance = date(annee, int(mois), int(jour))
        except ValueError:
            continue
        nouvel = indice_nouveau_pour(echeance, trimestre)
        if intervalle_touche_la_fenetre(nouvel) and nouvel > base:
            resultat.append({'date': echeance.isoformat(),
                             'indice_nouveau': f'{trimestre}-{nouvel[0]}',
                             'indice_precedent': f'{trimestre}-{nouvel[0] - 1}'})
    return resultat

def lire_pme(conn, id_locataire):
    """Documentation retirée de la version publique."""
    return {r[0]: {'statut': r[1], 'id_document': r[2], 'note': r[3]} for r in conn.execute(
        "SELECT date_echeance, statut, id_document, note FROM pme_preneur_echeances WHERE id_locataire=?",
        (id_locataire,)).fetchall()}

def echeances_pme_avec_statut(conn, id_locataire, references=None):
    """Documentation retirée de la version publique."""
    refs = references if references is not None else lire_references(conn, id_locataire)
    enregistres = lire_pme(conn, id_locataire)
    lignes = []
    for echeance in echeances_fenetre_pme(refs):
        connu = enregistres.get(echeance['date'], {})
        lignes.append({**echeance, 'statut': connu.get('statut') or 'inconnu',
                       'id_document': connu.get('id_document'), 'note': connu.get('note') or ''})
    return lignes

def documents_du_locataire(conn, id_locataire):
    """Documentation retirée de la version publique."""
    return [dict(zip(('id_document', 'type_document', 'nom_fichier'), r)) for r in conn.execute(
        "SELECT d.id_document, d.type_document, d.nom_fichier FROM documents d "
        "JOIN document_locataires dl ON dl.id_document = d.id_document WHERE dl.id_locataire=? "
        "ORDER BY d.date_emission DESC, d.id_document", (id_locataire,)).fetchall()]

def enregistrer_pme(conn, id_locataire, echeances, form, ip=''):
    """Documentation retirée de la version publique."""
    autorisees = {d['id_document'] for d in documents_du_locataire(conn, id_locataire)}
    for echeance in echeances:
        statut = form.get('pme_statut__' + echeance['date'])
        if statut is None:
            continue
        statut = statut.strip()
        if statut not in STATUTS_PME:
            raise ReferencesInvalides('Statut PME : choisissez oui, non ou inconnu.')
        piece = (form.get('pme_piece__' + echeance['date']) or '').strip() or None
        if piece is not None and piece not in autorisees:
            raise ReferencesInvalides('Pièce du statut PME : choisissez une pièce du dossier du locataire.')
        note = (form.get('pme_note__' + echeance['date']) or '').strip()
        if len(note) > 500:
            raise ReferencesInvalides('Note du statut PME : 500 caractères au plus.')
        avant = lire_pme(conn, id_locataire).get(echeance['date'])
        conn.execute("INSERT INTO pme_preneur_echeances (id_locataire, date_echeance, statut, id_document, note) "
                     "VALUES (?, ?, ?, ?, ?) ON CONFLICT(id_locataire, date_echeance) DO UPDATE SET "
                     "statut=excluded.statut, id_document=excluded.id_document, note=excluded.note",
                     (id_locataire, echeance['date'], statut, piece, note))
        if (avant or {}).get('statut') != statut:
            _journaliser(conn, 'statut_pme_preneur', 'locataire', id_locataire,
                         f"Statut PME du preneur pour l'échéance du {echeance['date']} : {statut}.",
                         (avant or {}).get('statut', ''), statut, ip)

def etat_commercial(conn, id_locataire, aujourd_hui):
    """Documentation retirée de la version publique."""
    references = lire_references(conn, id_locataire)
    if references is None:
        return {'etat': 'references_a_completer', 'raison': 'references_absentes', 'pme_inconnu': False,
                'echeances_pme': [], 'motif_triennale': ''}
    echeances = echeances_pme_avec_statut(conn, id_locataire, references)
    inconnues = [e for e in echeances if e['statut'] == 'inconnu']
    dues_inconnues = [e for e in inconnues if e['date'] <= aujourd_hui.isoformat()]
    return {'etat': 'references_a_completer' if dues_inconnues else 'calcul_c2',
            'raison': 'pme_inconnue' if dues_inconnues else '',

            'pme_inconnu': bool(inconnues) or triennale_pme_a_preciser(references), 'echeances_pme': echeances,
            'motif_triennale': motif_triennale(references)}

def enrichir_apercu_commercial(conn, ligne, aujourd_hui):
    """Documentation retirée de la version publique."""
    etat = etat_commercial(conn, ligne['id_locataire'], aujourd_hui)
    a_completer = etat['etat'] == 'references_a_completer'
    ligne.update(
        etat_commercial=etat['etat'], pme_inconnu=etat['pme_inconnu'], commercial_triennale=etat['motif_triennale'],
        commercial_motif=MOTIF_REFERENCES if a_completer else MOTIF_CALCUL,
        commercial_pastille=PASTILLE_REFERENCES if a_completer else PASTILLE_CALCUL)
