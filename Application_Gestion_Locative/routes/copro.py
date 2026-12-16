# -*- coding: utf-8 -*-
"""Documentation retirée de la version publique."""
import re
import sqlite3
from datetime import date as _date_sya

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from db import copro_controle as cc
from db.copro_controle import CoproInvalide
from db.core import get_db_context
from db.emprunts import date_fr, montant_saisi_en_centimes
from helpers import montant_fr
from services.depense_document import perimetre_document

bp = Blueprint('copro', __name__, url_prefix='/copro')

ERREURS_SAISIE = (CoproInvalide, sqlite3.IntegrityError, OverflowError)
_DATE_ISO_DANS_TEXTE = re.compile(r'(?<![0-9])([0-9]{4})-([0-9]{2})-([0-9]{2})(?![0-9])')

def message_refus(refus):
    """Documentation retirée de la version publique."""
    if isinstance(refus, CoproInvalide):
        return str(refus)
    return "Saisie refusée : une valeur est hors limites ou incohérente avec les données déjà enregistrées."

def dates_fr(texte):
    """Documentation retirée de la version publique."""
    return _DATE_ISO_DANS_TEXTE.sub(lambda m: f"{m.group(3)}/{m.group(2)}/{m.group(1)}", str(texte or ''))

LIBELLES_STATUT = {cc.CONFORME: 'Conforme', cc.ARRONDI: 'Arrondi', cc.ECART: 'Écart',
                   cc.BASE_MANQUANTE: 'Base manquante', cc.A_VERIFIER: 'À vérifier'}
CLASSES_STATUT = {cc.CONFORME: 'conforme', cc.ARRONDI: 'arrondi', cc.ECART: 'ecart', cc.BASE_MANQUANTE: 'manquante',
                  cc.A_VERIFIER: 'verifier'}
LIBELLES_NATURE = {'budget': 'Budget (provision)', 'fonds_travaux': 'Fonds de travaux', 'travaux': 'Travaux votés',
                   'avance': 'Avance / réserve', 'frais': 'Frais', 'regularisation': 'Régularisation',
                   'consommation': 'Consommation individualisée', 'autre': 'Autre'}
LIBELLES_METHODE = {'cumulative': 'cumulative', 'reste_dernier': 'reste au dernier appel'}

SPECS = {
    'copropriete': [('nom', 'Nom de la copropriété', 'text'), ('adresse', 'Adresse', 'text'),
                    ('id_syndic', 'Syndic', 'select'), ('id_societe', 'Société propriétaire', 'select'),
                    ('mois_debut_exercice', "Mois de début d'exercice (1-12)", 'int'), ('notes', 'Notes', 'text')],
    'lot': [('numero_lot', 'Numéro de lot', 'text'), ('designation', 'Désignation', 'text'),
            ('id_bien', 'Bien lié', 'select'), ('date_debut_propriete', 'Propriétaire depuis le', 'date'),
            ('date_fin_propriete', "Propriétaire jusqu'au (inclus)", 'date')],
    'cle': [('libelle', 'Libellé de la clé', 'text'), ('type', 'Type', 'select'),
            ('total_tantiemes', 'Total des tantièmes', 'int')],
    'exercice': [('date_debut', 'Début', 'date'), ('date_fin', 'Fin', 'date'), ('statut_budget', 'Budget', 'select'),
                 ('date_ag_budget', "Date de l'AG du budget", 'date'), ('autorisation_art43', "Autorisation de l'AG (décret du 17 mars 1967, art. 43)", 'check'),
                 ('nb_appels', "Nombre d'appels", 'int'), ('fonds_travaux_annuel_centimes', 'Fonds de travaux annuel (€)', 'euros'),
                 ('id_cle_fonds_travaux', 'Clé du fonds de travaux', 'select'), ('comptes_approuves', 'Comptes approuvés', 'tri'),
                 ('date_ag_comptes', "Date de l'AG des comptes", 'date')],
    'travaux': [('date_ag', "Date de l'AG", 'date'), ('numero_resolution', 'Résolution n°', 'text'),
                ('objet', 'Objet', 'text'), ('montant_vote_centimes', 'Montant voté (€)', 'euros'),
                ('id_cle', 'Clé de répartition', 'select')],
    'appel': [('id_exercice', 'Exercice', 'select'), ('rang', "Rang de l'appel", 'int'), ('date_emission', "Date d'émission", 'date'),
              ('date_exigibilite', "Date d'exigibilité", 'date'), ('total_annonce_centimes', 'Total annoncé (€)', 'euros'),
              ('id_document', "Avis d'appel (document existant)", 'doc'), ('notes', 'Notes', 'text')],
    'appel_ligne': [('nature', 'Nature', 'select'), ('id_cle', 'Clé', 'select'), ('id_travaux', 'Travaux', 'select'),
                    ('rang_echeance', "Rang d'échéance", 'int'), ('libelle', 'Libellé', 'text'),
                    ('montant_centimes', 'Montant (€)', 'euros'),
                    ('id_exercice_regularise', 'Exercice régularisé (si régularisation)', 'select')],
    'paiement': [('date_paiement', 'Date du paiement', 'date'), ('montant_centimes', 'Montant payé (€)', 'euros'),
                 ('id_releve_bancaire', 'Débit bancaire', 'select'), ('id_document', 'Preuve (document existant)', 'doc'),
                 ('notes', 'Notes', 'text')],
    'releve': [('date_arrete', "Arrêté au", 'date'), ('solde_annonce_centimes', 'Solde annoncé (€, + = dû par la SCI)', 'euros'),
               ('id_document', 'Relevé (document existant)', 'doc')],
}
PARENT = {'lot': 'id_copro', 'cle': 'id_copro', 'exercice': 'id_copro', 'travaux': 'id_copro',
          'appel': 'id_lot', 'paiement': 'id_lot', 'releve': 'id_lot', 'appel_ligne': 'id_appel'}
TITRES = {'copropriete': 'Copropriété', 'lot': 'Lot', 'cle': 'Clé de répartition', 'exercice': 'Exercice',
          'travaux': 'Travaux votés', 'appel': "Appel de fonds", 'appel_ligne': "Ligne d'appel", 'paiement': 'Paiement',
          'releve': 'Relevé de compte'}
OBJETS_PIECE = {'copro': 'copropriete', 'exercice': 'exercice', 'travaux': 'travaux', 'appel': 'appel',
                'paiement': 'paiement', 'releve': 'releve'}

def montant_global(centimes):
    """Documentation retirée de la version publique."""
    c = int(centimes or 0)
    euros = (abs(c) + 50) // 100
    return montant_fr((-euros if c < 0 else euros) * 100).replace(',00', '')

def montant_ecart(centimes):
    c = int(centimes or 0)
    return ('+' if c > 0 else '') + montant_fr(c)

def euros_saisie(centimes):
    """Documentation retirée de la version publique."""
    if centimes is None or centimes == '':
        return ''
    c = int(centimes)
    return f"{'-' if c < 0 else ''}{abs(c) // 100},{abs(c) % 100:02d}"

@bp.app_template_filter('copro_global')
def _filtre_global(c):
    return montant_global(c)

@bp.app_template_filter('copro_ecart')
def _filtre_ecart(c):
    return montant_ecart(c)

@bp.app_template_filter('copro_date')
def _filtre_date(iso):

    try:
        return date_fr(iso)
    except ValueError:
        return str(iso)

@bp.app_template_filter('copro_texte')
def _filtre_texte(texte):
    return dates_fr(texte)

def statut_global(s):
    """Documentation retirée de la version publique."""
    par = s['par_statut']
    if not s['nb_appels']:
        return cc.BASE_MANQUANTE
    if par.get(cc.ECART) or s['a_justifier_centimes']:
        return cc.ECART
    if par.get(cc.BASE_MANQUANTE):
        return cc.BASE_MANQUANTE
    if par.get(cc.A_VERIFIER):
        return cc.A_VERIFIER
    return cc.ARRONDI if par.get(cc.ARRONDI) else cc.CONFORME

def _lire(entite, form):
    """Documentation retirée de la version publique."""
    valeurs = {}
    for nom, libelle, genre in SPECS[entite]:
        brut = (form.get(nom) or '').strip() if genre != 'check' else form.get(nom)
        if genre == 'check':
            valeurs[nom] = 1 if brut else 0
        elif genre == 'euros':
            if not brut:
                valeurs[nom] = None
            else:
                centimes = montant_saisi_en_centimes(brut)
                if centimes is None:
                    raise CoproInvalide(f"{libelle} : montant illisible (saisissez par exemple 1 234,56).")
                valeurs[nom] = centimes
        else:
            valeurs[nom] = brut or None
    return valeurs

def _entier_ou_404(texte):
    try:
        return int(str(texte).strip())
    except (TypeError, ValueError):
        abort(404)

def _brut(entite, form):
    """Documentation retirée de la version publique."""
    valeurs = {nom: form.get(nom, '') for nom, _l, _g in SPECS[entite]}
    if entite in PARENT:
        valeurs[PARENT[entite]] = form.get(PARENT[entite], '')
    return valeurs

def _valeurs_ligne(entite, ligne):
    """Documentation retirée de la version publique."""
    v = {}
    for nom, _l, genre in SPECS[entite]:
        valeur = ligne.get(nom)
        v[nom] = euros_saisie(valeur) if genre == 'euros' else ('' if valeur is None else valeur)
    return v

def _rendre(modele, statut=200, **contexte):
    contexte.setdefault('erreur', None)
    contexte.setdefault('form_erreur', None)
    contexte.setdefault('valeurs', {})
    contexte.update(specs=SPECS, titres=TITRES, libelles_statut=LIBELLES_STATUT, classes_statut=CLASSES_STATUT,
                    libelles_nature=LIBELLES_NATURE, libelles_methode=LIBELLES_METHODE,
                    fondements=cc.FONDEMENTS_PIECES, mention_provisionnel=cc.MENTION_PROVISIONNEL)
    return render_template(modele, **contexte), statut

def _options_communes(conn):
    syndics = [(r['id_syndic'], r['nom']) for r in cc._requete(conn, "SELECT id_syndic, nom FROM syndics ORDER BY nom")]
    societes = [(r['id_societe'], r['nom_societe']) for r in cc._requete(
        conn, "SELECT id_societe, nom_societe FROM societes ORDER BY nom_societe")]
    return {'id_syndic': [('', '—')] + syndics, 'id_societe': [('', '—')] + societes,
            'type': [('generale', 'Générale'), ('speciale', 'Spéciale')],
            'statut_budget': [('vote', 'Voté'), ('non_vote', 'Non voté')],
            'comptes_approuves': [('', 'Inconnu'), ('1', 'Approuvés'), ('0', 'Non approuvés')],
            'nature': [(n, LIBELLES_NATURE[n]) for n in cc.NATURES_LIGNE]}

def _page_synthese(statut=200, **kw):
    with get_db_context() as conn:
        lignes = cc.synthese_tous_les_lots(conn)
        coproprietes = [c for c in cc.lister_coproprietes(conn) if not c['nb_lots']]
        options = _options_communes(conn)
    for ligne in lignes:
        ligne['statut'] = statut_global(ligne)
    totaux = {'lots': len(lignes), 'ecarts': sum(l['nb_ecarts'] for l in lignes),
              'a_justifier': sum(l['a_justifier_centimes'] for l in lignes),
              'a_justifier_defaveur': sum(l['a_justifier_defaveur_centimes'] for l in lignes),
              'a_justifier_faveur': sum(l['a_justifier_faveur_centimes'] for l in lignes)}
    return _rendre('copro/synthese.html', statut, lignes=lignes, sans_lot=coproprietes, totaux=totaux,
                   options=options, **kw)

def _page_copro(id_copro, statut=200, **kw):
    with get_db_context() as conn:
        copro = cc._ligne(conn, 'copro_coproprietes', 'id_copro', id_copro)
        if copro is None:
            abort(404)
        syndic = cc._requete_un(conn, "SELECT id_syndic, nom FROM syndics WHERE id_syndic = ?",
                                (copro['id_syndic'],)) if copro['id_syndic'] else None
        lots = cc._requete(conn, "SELECT * FROM copro_lots WHERE id_copro = ? ORDER BY numero_lot, id_lot", (id_copro,))
        cles = cc._requete(conn, "SELECT * FROM copro_cles WHERE id_copro = ? ORDER BY libelle, id_cle", (id_copro,))
        tantiemes = {(r['id_lot'], r['id_cle']): r['tantiemes'] for r in cc._requete(
            conn, "SELECT t.id_lot, t.id_cle, t.tantiemes FROM copro_tantiemes t JOIN copro_lots l ON l.id_lot = t.id_lot "
                  "WHERE l.id_copro = ?", (id_copro,))}
        exercices = cc._requete(conn, "SELECT * FROM copro_exercices WHERE id_copro = ? ORDER BY date_debut DESC", (id_copro,))
        for e in exercices:
            e['budget'] = {r['id_cle']: r for r in cc._requete(
                conn, "SELECT * FROM copro_budget_lignes WHERE id_exercice = ?", (e['id_exercice'],))}
            e['nb_appels_saisis'] = cc._compte(conn, "SELECT COUNT(*) FROM copro_appels WHERE id_exercice = ?",
                                               (e['id_exercice'],))
            e['roles'] = cc.roles_pieces_exercice(e)
        travaux = cc._requete(conn, "SELECT * FROM copro_travaux WHERE id_copro = ? ORDER BY date_ag DESC, id_travaux",
                              (id_copro,))
        for t in travaux:
            t['echeances'] = cc._requete(conn, "SELECT * FROM copro_travaux_echeances WHERE id_travaux = ? ORDER BY rang",
                                         (t['id_travaux'],))
            somme = sum((cc.Fraction(e['fraction_num'], e['fraction_den']) for e in t['echeances']), cc.Fraction(0))
            t['fractions'] = f"{somme.numerator}/{somme.denominator}"
            t['complet'] = somme == 1
        pieces = {'copro': cc.pieces_par_objet(conn, 'copro', [id_copro]),
                  'exercice': cc.pieces_par_objet(conn, 'exercice', [e['id_exercice'] for e in exercices]),
                  'travaux': cc.pieces_par_objet(conn, 'travaux', [t['id_travaux'] for t in travaux])}
        options = _options_communes(conn)
        options['id_bien'] = [('', '—')] + [(r['id_bien'], r['adresse_complete'] or r['id_bien']) for r in cc._requete(
            conn, "SELECT b.id_bien, b.adresse_complete FROM biens b "
                  + ("WHERE b.id_societe = ? " if copro['id_societe'] else "")
                  + "ORDER BY b.adresse_complete", (copro['id_societe'],) if copro['id_societe'] else ())]
        options['id_cle'] = [(str(c['id_cle']), c['libelle']) for c in cles]
        options['id_cle_fonds_travaux'] = [('', 'Clé générale (par défaut)')] + options['id_cle']
        documents = cc.documents_proposables(conn, id_copro)
    return _rendre('copro/base_calcul.html', statut, copro=copro, syndic=syndic, lots=lots, cles=cles,
                   tantiemes=tantiemes, exercices=exercices, travaux=travaux, pieces=pieces, options=options,
                   documents=documents, **kw)

def _page_lot(id_lot, exercice_demande=None, statut=200, **kw):
    with get_db_context() as conn:
        res = cc.controler_lot_sql(conn, id_lot)
        if res is None:
            abort(404)
        dossier = res['dossier']
        propositions = cc.proposer_paiements(conn, id_lot)
        documents = cc.documents_proposables(conn, dossier['copro']['id_copro'])
        options = _options_communes(conn)
        pieces_appel = cc.pieces_par_objet(conn, 'appel', [a['id_appel'] for a in dossier['appels']])
    for a in dossier['appels']:
        if a.get('id_document') and not any(p['role'] == 'avis' and p['id_document'] == a['id_document']
                                             for p in pieces_appel[a['id_appel']]):
            pieces_appel[a['id_appel']].insert(0, {'role': 'avis', 'id_document': a['id_document'], 'nom_fichier': '',
                                                   'existe': a['id_document'] in dossier['documents_existants']})
    exercices = sorted(dossier['exercices'], key=lambda e: e['date_debut'], reverse=True)
    avec_appels = [e['id_exercice'] for e in exercices if any(a.get('id_exercice') == e['id_exercice'] for a in dossier['appels'])]
    if exercice_demande == 'tous':
        id_exercice = None
    elif exercice_demande and str(exercice_demande).isdigit() and int(exercice_demande) in {e['id_exercice'] for e in exercices}:
        id_exercice = int(exercice_demande)
    else:
        id_exercice = avec_appels[0] if avec_appels else None
    par_id_appel = {a['id_appel']: a for a in dossier['appels']}
    vue = cc.vue_exercice(res, id_exercice)
    appels = []
    for r in res['appels']:
        if id_exercice is not None and r['id_exercice'] != id_exercice:
            continue
        r = dict(r)
        r['appel'] = par_id_appel[r['id_appel']]

        r['exercice_regularise_defaut'] = cc.exercice_imputation_regularisation(
            {}, r['date_exigibilite'], dossier['exercices'], dossier['copro']['id_copro'], r['id_exercice'])
        appels.append(r)
    regul = vue['regularisations']
    options['id_exercice'] = [('', 'Hors budget')] + [(str(e['id_exercice']), f"{date_fr(e['date_debut'])} → {date_fr(e['date_fin'])}")
                                                       for e in exercices]
    options['id_cle'] = [('', '—')] + [(str(c['id_cle']), c['libelle']) for c in dossier['cles'].values()]
    options['id_travaux'] = [('', '—')] + [(str(t['id_travaux']), t['objet']) for t in dossier['travaux'].values()]
    options['id_exercice_regularise'] = [('', 'Selon la date de l’appel')] + options['id_exercice'][1:]
    options['id_releve_bancaire'] = [('', 'Saisie libre (aucun débit choisi)')] + [
        (p['id_ligne'], f"{date_fr(p['date_operation'])} · {p['libelle'][:40]} · {montant_fr(p['montant_centimes'])}",
         euros_saisie(p['montant_centimes'])) for p in propositions]
    return _rendre('copro/controle.html', statut, lot=dossier['lot'], copro=dossier['copro'], syndic=dossier['syndic'],
                   exercices=exercices, id_exercice=id_exercice, appels=appels, regul=regul, compte=res['compte'],
                   pieces_manquantes=res['pieces_manquantes'], synthese=vue['synthese'], alertes=res['alertes'],
                   alertes_justifier=vue['alertes_justifier'], alertes_provision=vue['alertes_provision'],
                   options=options, documents=documents, propositions=propositions,
                   cles=dossier['cles'], pieces_appel=pieces_appel, **kw)

def _page_pour(conn, entite, ident):
    """Documentation retirée de la version publique."""
    if entite == 'copropriete':
        return ('copro', ident)
    table, pk = {'lot': ('copro_lots', 'id_lot'), 'cle': ('copro_cles', 'id_cle'), 'exercice': ('copro_exercices', 'id_exercice'),
                 'travaux': ('copro_travaux', 'id_travaux'), 'appel': ('copro_appels', 'id_appel'),
                 'paiement': ('copro_paiements', 'id_paiement'), 'releve': ('copro_releves', 'id_releve'),
                 'appel_ligne': ('copro_appel_lignes', 'id_ligne')}[entite]
    ligne = cc._ligne(conn, table, pk, ident)
    if ligne is None:
        abort(404)
    if entite in ('lot', 'cle', 'exercice', 'travaux'):
        return ('copro', ligne['id_copro'])
    if entite == 'appel_ligne':
        ligne = cc._ligne(conn, 'copro_appels', 'id_appel', ligne['id_appel'])
    return ('lot', ligne['id_lot'])

def _parent_ou_404(entite, form):
    """Documentation retirée de la version publique."""
    champ = PARENT[entite]
    ident = _entier_ou_404(form.get(champ))
    with get_db_context() as conn:
        if champ == 'id_copro':
            if cc._ligne(conn, 'copro_coproprietes', 'id_copro', ident) is None:
                abort(404)
            return ('copro', ident)
        if champ == 'id_lot':
            if cc._ligne(conn, 'copro_lots', 'id_lot', ident) is None:
                abort(404)
            return ('lot', ident)
        appel = cc._ligne(conn, 'copro_appels', 'id_appel', ident)
        if appel is None:
            abort(404)
        return ('lot', appel['id_lot'])

def _aller(page, exercice=None):
    if page[0] == 'synthese':
        return redirect(url_for('copro.synthese'))
    if page[0] == 'copro':
        return redirect(url_for('copro.base_calcul', id_copro=page[1]))
    return redirect(url_for('copro.controle', id_lot=page[1], exercice=exercice) if exercice else
                    url_for('copro.controle', id_lot=page[1]))

def _reafficher(page, entite, message, form, exercice=None, ident=None):
    """Documentation retirée de la version publique."""
    kw = dict(erreur=message, form_erreur=entite, valeurs=_brut(entite, form) if entite in SPECS else dict(form))
    if page[0] == 'synthese':
        return _page_synthese(422, **kw)
    if page[0] == 'copro':
        return _page_copro(page[1], 422, **kw)
    return _page_lot(page[1], exercice, 422, **kw)

@bp.route('/')
def synthese():
    return _page_synthese()

@bp.route('/<int:id_copro>')
def base_calcul(id_copro):
    return _page_copro(id_copro)

@bp.route('/lot/<int:id_lot>')
def controle(id_lot):
    return _page_lot(id_lot, request.args.get('exercice'))

@bp.route('/<entite>/<int:ident>/modifier', methods=['GET', 'POST'])
def modifier_objet(entite, ident):
    if entite not in SPECS:
        abort(404)
    table, pk = cc._entite(entite)[:2]
    with get_db_context() as conn:
        ligne = cc._ligne(conn, table, pk, ident)
        if ligne is None:
            abort(404)
        page = _page_pour(conn, entite, ident)
        options = _options_communes(conn)
        id_copro = ident if entite == 'copropriete' else None
        if entite in ('lot', 'cle', 'exercice', 'travaux'):
            id_copro = ligne['id_copro']
        elif entite != 'copropriete':
            id_lot = page[1]
            id_copro = cc._ligne(conn, 'copro_lots', 'id_lot', id_lot)['id_copro']
        cles = cc._requete(conn, "SELECT id_cle, libelle FROM copro_cles WHERE id_copro = ? ORDER BY libelle", (id_copro,))
        exercices = cc._requete(conn, "SELECT * FROM copro_exercices WHERE id_copro = ? ORDER BY date_debut DESC", (id_copro,))
        travaux = cc._requete(conn, "SELECT id_travaux, objet FROM copro_travaux WHERE id_copro = ?", (id_copro,))
        options['id_bien'] = [('', '—')] + [(r['id_bien'], r['adresse_complete'] or r['id_bien']) for r in cc._requete(
            conn, "SELECT id_bien, adresse_complete FROM biens ORDER BY adresse_complete")]
        documents = cc.documents_proposables(conn, id_copro)
    options['id_cle'] = [('', '—')] + [(str(c['id_cle']), c['libelle']) for c in cles]
    options['id_cle_fonds_travaux'] = [('', 'Clé générale (par défaut)')] + options['id_cle'][1:]
    options['id_exercice'] = [('', 'Hors budget')] + [(str(e['id_exercice']), f"{date_fr(e['date_debut'])} → {date_fr(e['date_fin'])}")
                                                      for e in exercices]
    options['id_travaux'] = [('', '—')] + [(str(t['id_travaux']), t['objet']) for t in travaux]
    options['id_exercice_regularise'] = [('', 'Selon la date de l’appel')] + options['id_exercice'][1:]
    options['id_releve_bancaire'] = [('', 'Saisie libre'), (ligne.get('id_releve_bancaire') or '', ligne.get('id_releve_bancaire') or '')] \
        if entite == 'paiement' and ligne.get('id_releve_bancaire') else [('', 'Saisie libre')]
    if request.method == 'POST':
        try:
            valeurs = _lire(entite, request.form)
            with get_db_context(commit=True) as conn:
                cc.modifier(conn, entite, ident, **valeurs)
        except ERREURS_SAISIE as refus:
            return _rendre('copro/modifier.html', 422, entite=entite, ident=ident, options=options, documents=documents,
                           retour=page, erreur=message_refus(refus), valeurs=_brut(entite, request.form))
        flash(f"{TITRES[entite]} modifié(e).", 'success')
        _avertir_doublon_de_rang(entite, ident)
        return _aller(page, request.form.get('retour_exercice') or None)
    return _rendre('copro/modifier.html', 200, entite=entite, ident=ident, options=options, documents=documents,
                   retour=page, valeurs=_valeurs_ligne(entite, ligne))

def _avertir_doublon_de_rang(entite, ident):
    """Documentation retirée de la version publique."""
    if entite != 'appel' or not ident:
        return
    with get_db_context() as conn:
        autres = cc.appels_meme_rang(conn, ident)
    if autres:
        flash(f"Attention : un appel de même rang existe déjà pour cet exercice (appel n°{autres[0]['id_appel']} du "
              f"{date_fr(autres[0]['date_exigibilite'])}). Le second sera contrôlé comme un doublon : son attendu est nul.",
              'warning')

@bp.route('/creer/<entite>', methods=['POST'])
def creer_objet(entite):
    if entite != 'copropriete' and entite not in PARENT:
        abort(404)
    if entite not in SPECS:
        abort(404)
    exercice = request.form.get('retour_exercice') or None
    page = ('synthese', None) if entite == 'copropriete' else _parent_ou_404(entite, request.form)
    try:
        valeurs = _lire(entite, request.form)
        if entite != 'copropriete':
            valeurs[PARENT[entite]] = _entier_ou_404(request.form.get(PARENT[entite]))
        with get_db_context(commit=True) as conn:
            ident = cc.creer(conn, entite, **valeurs)
            if entite == 'copropriete':
                page = ('copro', ident)
    except ERREURS_SAISIE as refus:
        return _reafficher(page, entite, message_refus(refus), request.form, exercice)
    flash(f"{TITRES[entite]} enregistré(e).", 'success')
    _avertir_doublon_de_rang(entite, ident)
    return _aller(page, exercice)

NATURES_LIBRES = ('fonds_travaux', 'travaux', 'avance', 'frais', 'regularisation', 'autre')
NB_LIBRES, MAX_LIBRES = 3, 20

def _montant_ligne(brut, nom):
    """Documentation retirée de la version publique."""
    brut = (brut or '').strip()
    if not brut:
        return None
    centimes = montant_saisi_en_centimes(brut)
    if centimes is None:
        raise CoproInvalide(f"Ligne {nom} : montant illisible (saisissez par exemple 1 234,56).")
    return centimes

def _nb_libres(valeurs):
    try:
        n = int(valeurs.get('nb_libres') or NB_LIBRES)
    except (TypeError, ValueError):
        n = NB_LIBRES
    return max(NB_LIBRES, min(n, MAX_LIBRES))

def _avec_fonds(exo):
    return bool(exo and (exo['fonds_travaux_annuel_centimes'] or 0) > 0)

def _lignes_de_la_grille(form, cles, exo):
    """Documentation retirée de la version publique."""
    lignes = []
    for c in cles:
        m = _montant_ligne(form.get(f"cle_{c['id_cle']}"), c['libelle'])
        if m is not None:

            libelle = (form.get(f"cle_{c['id_cle']}_libelle") or '').strip() or c['libelle']
            lignes.append({'_nom': c['libelle'], 'nature': 'budget', 'id_cle': c['id_cle'], 'libelle': libelle,
                           'montant_centimes': m})
    if _avec_fonds(exo):
        m = _montant_ligne(form.get('ft_montant'), 'Fonds de travaux')
        if m is not None:
            lignes.append({'_nom': 'Fonds de travaux', 'nature': 'fonds_travaux', 'id_cle': exo['id_cle_fonds_travaux'],
                           'libelle': (form.get('ft_libelle') or '').strip() or 'Fonds de travaux',
                           'montant_centimes': m})
    for i in range(1, _nb_libres(form) + 1):
        libelle = (form.get(f'l{i}_libelle') or '').strip()
        nom = libelle or f"libre n°{i}"
        m = _montant_ligne(form.get(f'l{i}_montant'), nom)
        if m is None:
            continue
        lignes.append({'_nom': nom, 'libelle': libelle, 'montant_centimes': m,
                       **{champ: (form.get(f'l{i}_{champ}') or '').strip() or None
                          for champ in ('nature', 'id_cle', 'id_travaux', 'rang_echeance', 'id_exercice_regularise')}})
    return lignes

def _valeurs_grille_appel(appel, lignes, cles, exo):
    """Documentation retirée de la version publique."""
    v = _valeurs_ligne('appel', appel)
    ids_cles, vues, libres, ok = {c['id_cle'] for c in cles}, set(), [], True
    for l in lignes:
        if l['nature'] == 'budget':
            if l['id_cle'] not in ids_cles or l['id_cle'] in vues or l['id_travaux'] is not None or l['rang_echeance'] is not None:
                ok = False
                continue
            vues.add(l['id_cle'])
            v[f"cle_{l['id_cle']}"] = euros_saisie(l['montant_centimes'])
            v[f"cle_{l['id_cle']}_libelle"] = l['libelle'] or ''
        elif l['nature'] == 'fonds_travaux':
            if (not _avec_fonds(exo) or 'ft_montant' in v or l['id_cle'] != exo['id_cle_fonds_travaux']
                    or l['id_travaux'] is not None or l['rang_echeance'] is not None):
                libres.append(l)
                continue
            v['ft_montant'] = euros_saisie(l['montant_centimes'])
            v['ft_libelle'] = l['libelle'] or ''
        elif l['nature'] in NATURES_LIBRES:
            libres.append(l)
        else:
            ok = False
    for i, l in enumerate(libres, 1):
        for champ in ('nature', 'id_cle', 'id_travaux', 'rang_echeance', 'id_exercice_regularise', 'libelle'):
            v[f'l{i}_{champ}'] = '' if l[champ] is None else l[champ]
        v[f'l{i}_montant'] = euros_saisie(l['montant_centimes'])
    v['nb_libres'] = str(max(NB_LIBRES, len(libres)))
    return v, ok and len(libres) <= MAX_LIBRES

def _exercice_de_la_copro(conn, id_copro, brut):
    if brut is not None and str(brut).strip().isdigit():
        exo = cc._ligne(conn, 'copro_exercices', 'id_exercice', int(str(brut).strip()))
        if exo is not None and exo['id_copro'] == id_copro:
            return exo
    return None

def _contexte_grille(id_lot, id_appel, exercice_demande):
    """Documentation retirée de la version publique."""
    with get_db_context() as conn:
        appel = None
        if id_appel is not None:
            appel = cc._ligne(conn, 'copro_appels', 'id_appel', id_appel)
            if appel is None:
                abort(404)
            id_lot = appel['id_lot']
        lot = cc._ligne(conn, 'copro_lots', 'id_lot', id_lot)
        if lot is None:
            abort(404)
        id_copro = lot['id_copro']
        ctx = {'lot': lot, 'appel': appel, 'copro': cc._ligne(conn, 'copro_coproprietes', 'id_copro', id_copro),
               'cles': cc._requete(conn, "SELECT id_cle, libelle FROM copro_cles WHERE id_copro = ? ORDER BY libelle, id_cle",
                                   (id_copro,)),
               'exercices': cc._requete(conn, "SELECT * FROM copro_exercices WHERE id_copro = ? ORDER BY date_debut DESC",
                                        (id_copro,)),
               'travaux': cc._requete(conn, "SELECT id_travaux, objet FROM copro_travaux WHERE id_copro = ? ORDER BY objet",
                                      (id_copro,)),
               'documents': cc.documents_proposables(conn, id_copro),
               'appels_lot': cc._requete(conn, "SELECT id_exercice, rang FROM copro_appels WHERE id_lot = ?", (id_lot,)),
               'lignes': cc._requete(conn, "SELECT * FROM copro_appel_lignes WHERE id_appel = ? ORDER BY id_ligne", (id_appel,))
               if appel else []}
        ctx['exo'] = _exercice_de_la_copro(conn, id_copro, appel['id_exercice'] if appel and exercice_demande is None
                                           else exercice_demande)
    return ctx

def _prerempli_appel(id_lot, id_document):
    """Documentation retirée de la version publique."""
    with get_db_context() as conn:
        return preremplissage_appel(conn, id_document, id_lot)

def _page_grille(id_lot, id_appel=None, exercice_demande=None, statut=200, valeurs=None, erreur=None, total_info=None,
                 hors_grille=False, depuis_document=None):
    ctx = _contexte_grille(id_lot, id_appel, exercice_demande)
    prerempli = None
    if depuis_document and id_appel is None and valeurs is None:
        prerempli = _prerempli_appel(ctx['lot']['id_lot'], depuis_document)
    exo, appel = ctx['exo'], ctx['appel']

    hors = appel is None and exo is None and exercice_demande == 'hors'
    choix_requis = appel is None and exo is None and not hors and valeurs is None
    if valeurs is None:
        if appel is not None:
            valeurs, montrable = _valeurs_grille_appel(appel, ctx['lignes'], ctx['cles'], exo)
            hors_grille = hors_grille or not montrable
        else:
            manquants = cc.rangs_manquants(ctx['appels_lot'], exo['id_exercice'], exo['nb_appels']) if exo else []
            valeurs = {'id_exercice': exo['id_exercice'] if exo else '', 'rang': manquants[0] if manquants else ''}
            if prerempli:
                champs = dict(prerempli['champs'])
                if 'total_annonce_centimes' in champs:
                    champs['total_annonce_centimes'] = euros_saisie(champs['total_annonce_centimes'])
                valeurs.update(champs)
    notices = None
    if prerempli:
        indice = None if exo else exercice_contenant(ctx['exercices'], prerempli['date_avis'])
        notices = {'messages': prerempli['messages'], 'refus': prerempli['refus'], 'existant': prerempli['existant'],
                   'indice_exercice': indice}
    options = {'nature': [('', '—')] + [(n, LIBELLES_NATURE[n]) for n in NATURES_LIBRES],
               'id_cle': [('', '—')] + [(str(c['id_cle']), c['libelle']) for c in ctx['cles']],
               'id_travaux': [('', '—')] + [(str(t['id_travaux']), t['objet']) for t in ctx['travaux']],
               'id_exercice_regularise': [('', 'Selon la date de l’appel')] + [
                   (str(e['id_exercice']), f"{date_fr(e['date_debut'])} → {date_fr(e['date_fin'])}") for e in ctx['exercices']]}
    id_exercice = exo['id_exercice'] if exo else ''
    retour = url_for('copro.controle', id_lot=ctx['lot']['id_lot'], exercice=id_exercice or 'tous')
    action = (url_for('copro.appel_grille', id_appel=appel['id_appel']) if appel is not None
              else url_for('copro.appel_nouveau', id_lot=ctx['lot']['id_lot']))
    return _rendre('copro/appel_grille.html', statut, lot=ctx['lot'], copro=ctx['copro'], appel=appel, cles=ctx['cles'],
                   exercices=ctx['exercices'], exo=exo, id_exercice=id_exercice, options=options, valeurs=valeurs,
                   documents=ctx['documents'], erreur=erreur, total_info=total_info, hors_grille=hors_grille,
                   hors=hors, choix_requis=choix_requis, depuis_document=depuis_document if prerempli else None,
                   notices=notices,
                   avec_fonds=_avec_fonds(exo), nb_libres=_nb_libres(valeurs), action=action, retour=retour)

def _couple_confirme(brut):
    """Documentation retirée de la version publique."""
    morceaux = (brut or '').split(':')
    if len(morceaux) != 2 or not all(re.fullmatch(r'-?\d{1,15}', m) for m in morceaux):
        return None
    return int(morceaux[0]), int(morceaux[1])

def _traiter_grille(id_lot, id_appel):
    """Documentation retirée de la version publique."""
    form = request.form
    demande = form.get('id_exercice') or ('hors' if form.get('hors_budget') == '1' else None)
    ctx = _contexte_grille(id_lot, id_appel, demande)
    lot, appel, exo = ctx['lot'], ctx['appel'], ctx['exo']
    if appel is not None and not _valeurs_grille_appel(appel, ctx['lignes'], ctx['cles'], exo)[1]:
        return _page_grille(None, id_appel, demande, 422, valeurs=dict(form.items()), hors_grille=True)
    if appel is None and demande is None:
        return _page_grille(lot['id_lot'], None, None, 422,
                            erreur="Choisissez l’exercice de l’appel, ou « Hors budget », puis saisissez les montants.")
    try:
        valeurs = _lire('appel', form)
        lignes = _lignes_de_la_grille(form, ctx['cles'], exo)
        confirme = _couple_confirme(form.get('total_confirme'))
        with get_db_context(commit=True) as conn:
            if appel is not None:
                ident = cc.remplacer_lignes_appel(conn, appel['id_appel'], valeurs, lignes, confirme)
            else:
                valeurs['id_lot'] = lot['id_lot']
                ident = cc.creer_appel_complet(conn, valeurs, lignes, confirme)
    except cc.TotalImprimeDifferent as refus:
        return _page_grille(None if appel else lot['id_lot'], id_appel, demande, 422, valeurs=dict(form.items()),
                            erreur=message_refus(refus), total_info=(refus.somme_centimes, refus.total_centimes))
    except ERREURS_SAISIE as refus:
        return _page_grille(None if appel else lot['id_lot'], id_appel, demande, 422, valeurs=dict(form.items()),
                            erreur=message_refus(refus))
    flash("Appel de fonds enregistré, lignes comprises.", 'success')
    _avertir_doublon_de_rang('appel', ident)
    return _aller(('lot', lot['id_lot']), valeurs.get('id_exercice') or None)

@bp.route('/lot/<int:id_lot>/appel/nouveau', methods=['GET', 'POST'])
def appel_nouveau(id_lot):
    if request.method == 'POST':
        return _traiter_grille(id_lot, None)
    return _page_grille(id_lot, None, request.args.get('exercice'), depuis_document=request.args.get('depuis_document') or None)

@bp.route('/appel/<int:id_appel>/grille', methods=['GET', 'POST'])
def appel_grille(id_appel):
    if request.method == 'POST':
        return _traiter_grille(None, id_appel)
    return _page_grille(None, id_appel)

TYPES_APPEL = ('Appel de fonds', 'Appel de fonds copropriété', 'Appel de charges syndic')
TYPE_RELEVE = 'Relevé de compte copropriétaire'
MESSAGE_AUTRE_LOT = 'Ce document ne concerne pas ce lot.'

def _archive(doc):
    return bool(doc.get('archive') or doc.get('statut') == 'Archive')

def _genre(doc):
    """Documentation retirée de la version publique."""
    if doc.get('type_document') in TYPES_APPEL:
        return 'appel'
    if doc.get('type_document') == TYPE_RELEVE:
        return 'releve'
    return None

def objet_deja_lie(conn, genre, id_document):
    """Documentation retirée de la version publique."""
    table, cle = ('copro_appels', 'id_appel') if genre == 'appel' else ('copro_releves', 'id_releve')
    ligne = conn.execute(f"SELECT {cle} FROM {table} WHERE id_document = ? ORDER BY {cle} LIMIT 1",
                         (id_document,)).fetchone()
    return ligne[0] if ligne else None

def bouton_controle_syndic(doc):
    """Documentation retirée de la version publique."""
    if not doc:
        return None
    genre = _genre(doc)
    if genre is None or _archive(doc):
        return None
    identifiant = doc.get('id_document')
    if not identifiant or str(identifiant).startswith('DL-'):
        return None
    with get_db_context() as conn:
        return {'genre': genre, 'deja': objet_deja_lie(conn, genre, identifiant)}

def charger_document(conn, id_document):
    ligne = conn.execute('SELECT * FROM documents WHERE id_document = ?', (id_document,)).fetchone()
    return dict(ligne) if ligne else None

def lots_candidats(conn, doc):
    """Documentation retirée de la version publique."""
    clauses, params = [], []
    if doc.get('type_entite') == 'syndic' and doc.get('id_entite'):
        clauses.append('c.id_syndic = ?')
        params.append(doc['id_entite'])
    relations, _societe = perimetre_document(conn, doc)
    biens = [b for b, _s in relations]
    if biens:
        clauses.append(f"l.id_bien IN ({', '.join('?' * len(biens))})")
        params += biens
    if not clauses:
        return []
    return cc._requete(conn, f"""SELECT l.id_lot, l.numero_lot, l.designation, c.id_copro, c.nom AS nom_copro
                                 FROM copro_lots l JOIN copro_coproprietes c ON c.id_copro = l.id_copro
                                 WHERE {' OR '.join(clauses)} ORDER BY c.nom, l.numero_lot, l.id_lot""", params)

def date_document(doc):
    """Documentation retirée de la version publique."""
    brut = str(doc.get('date_emission') or '').strip()
    if len(brut) < 10:
        return None
    try:
        return _date_sya.fromisoformat(brut[:10])
    except ValueError:
        return None

def montant_document(doc):
    """Documentation retirée de la version publique."""
    cents = doc.get('montant_cents')
    if isinstance(cents, int) and not isinstance(cents, bool) and cents > 0:
        return cents
    return None

def exercice_contenant(exercices, jour):
    """Documentation retirée de la version publique."""
    if jour is None:
        return None
    iso = jour.isoformat()
    for exo in exercices:
        if exo['date_debut'] <= iso <= exo['date_fin']:
            return exo
    return None

MESSAGES_AUTRE_GENRE = {'appel': "Ce document n'est pas un appel de fonds : le formulaire est vide.",
                        'releve': "Ce document n'est pas un relevé de compte : le formulaire est vide."}

def _base(conn, id_document, id_lot, genre):
    """Documentation retirée de la version publique."""
    sortie = dict(champs={}, messages=[], refus=None, existant=None, date_avis=None)
    doc = charger_document(conn, id_document) if id_document else None
    if doc is None:
        sortie['refus'] = "Ce document n'existe pas : le formulaire est vide."
        return sortie, None
    if _archive(doc):
        sortie['refus'] = 'Ce document est archivé : le formulaire est vide.'
        return sortie, doc
    if str(id_document).startswith('DL-'):
        sortie['refus'] = 'Ce document ne peut pas être repris ici : le formulaire est vide.'
        return sortie, doc
    if _genre(doc) != genre:
        sortie['refus'] = MESSAGES_AUTRE_GENRE[genre]
        return sortie, doc
    if not any(l['id_lot'] == id_lot for l in lots_candidats(conn, doc)):
        sortie['refus'] = MESSAGE_AUTRE_LOT
        return sortie, doc
    return sortie, doc

def preremplissage_appel(conn, id_document, id_lot):
    """Documentation retirée de la version publique."""
    sortie, doc = _base(conn, id_document, id_lot, 'appel')
    if sortie['refus']:
        return sortie
    deja = objet_deja_lie(conn, 'appel', id_document)
    if deja:
        sortie['existant'] = cc._ligne(conn, 'copro_appels', 'id_appel', deja)
        return sortie
    champs = {'id_document': id_document}
    cents = montant_document(doc)
    if cents is not None:
        champs['total_annonce_centimes'] = cents
    else:
        sortie['messages'].append('à vérifier : total non lu sur le document')
    jour = date_document(doc)
    if jour is not None:
        champs['date_emission'] = jour.isoformat()
        sortie['date_avis'] = jour
        sortie['messages'].append("à vérifier : date d'émission reprise du document")
    sortie['champs'] = champs
    return sortie

def preremplissage_releve(conn, id_document, id_lot):
    """Documentation retirée de la version publique."""
    sortie, doc = _base(conn, id_document, id_lot, 'releve')
    if sortie['refus']:
        return sortie
    deja = objet_deja_lie(conn, 'releve', id_document)
    if deja:
        sortie['existant'] = cc._ligne(conn, 'copro_releves', 'id_releve', deja)
        return sortie
    sortie['champs'] = {'id_document': id_document}
    jour = date_document(doc)
    if jour is not None:
        sortie['messages'].append(f"Document daté du {jour.strftime('%d/%m/%Y')} : vérifiez la date d'arrêté du relevé.")
    else:
        sortie['messages'].append("Date non lue sur le document : saisissez la date d'arrêté du relevé.")
    cents = montant_document(doc)
    if cents is not None:
        sortie['messages'].append(f"Montant lu sur le document : {montant_fr(cents)} ; le sens, dû ou en votre faveur, "
                                  "est à vérifier.")
    return sortie

@bp.route('/depuis-document/<id_document>')
def depuis_document(id_document):
    with get_db_context() as conn:
        doc = charger_document(conn, id_document)
        if doc is None:
            abort(404)
        candidats = lots_candidats(conn, doc)
    bouton = bouton_controle_syndic(doc)
    if bouton is None:
        abort(404)
    cible = 'copro.appel_nouveau' if bouton['genre'] == 'appel' else 'copro.releve_nouveau'
    if len(candidats) == 1:
        return redirect(url_for(cible, id_lot=candidats[0]['id_lot'], depuis_document=id_document))
    liens = [dict(lot, url=url_for(cible, id_lot=lot['id_lot'], depuis_document=id_document)) for lot in candidats]
    return _rendre('copro/depuis_document.html', 200, doc=doc, genre=bouton['genre'], lots=liens)

@bp.route('/appel/<int:id_appel>/voir')
def voir_appel(id_appel):
    """Documentation retirée de la version publique."""
    with get_db_context() as conn:
        appel = cc._ligne(conn, 'copro_appels', 'id_appel', id_appel)
    if appel is None:
        abort(404)
    return redirect(url_for('copro.controle', id_lot=appel['id_lot'], exercice=appel['id_exercice'] or 'tous',
                            _anchor=f"appel-{id_appel}"))

@bp.route('/releve/<int:id_releve>/voir')
def voir_releve(id_releve):
    """Documentation retirée de la version publique."""
    with get_db_context() as conn:
        releve = cc._ligne(conn, 'copro_releves', 'id_releve', id_releve)
    if releve is None:
        abort(404)
    return redirect(url_for('copro.controle', id_lot=releve['id_lot'], exercice='tous'))

def _page_releve(id_lot, depuis, statut=200, valeurs=None, erreur=None):
    with get_db_context() as conn:
        lot = cc._ligne(conn, 'copro_lots', 'id_lot', id_lot)
        if lot is None:
            abort(404)
        copro = cc._ligne(conn, 'copro_coproprietes', 'id_copro', lot['id_copro'])
        documents = cc.documents_proposables(conn, lot['id_copro'])
        prerempli = preremplissage_releve(conn, depuis, id_lot) if depuis else None
    if valeurs is None:
        valeurs = dict(prerempli['champs']) if prerempli else {}
    return _rendre('copro/releve_nouveau.html', statut, lot=lot, copro=copro, documents=documents, valeurs=valeurs,
                   erreur=erreur, notices=prerempli, depuis_document=depuis,
                   retour=url_for('copro.controle', id_lot=id_lot))

@bp.route('/lot/<int:id_lot>/releve/nouveau', methods=['GET', 'POST'])
def releve_nouveau(id_lot):
    if request.method == 'POST':
        try:
            valeurs = _lire('releve', request.form)
            with get_db_context(commit=True) as conn:
                cc.creer(conn, 'releve', id_lot=id_lot, **valeurs)
        except ERREURS_SAISIE as refus:
            return _page_releve(id_lot, None, 422, valeurs=_brut('releve', request.form), erreur=message_refus(refus))
        flash(f"{TITRES['releve']} enregistré(e).", 'success')
        return _aller(('lot', id_lot))
    return _page_releve(id_lot, request.args.get('depuis_document') or None)

@bp.route('/<entite>/<int:ident>/supprimer', methods=['POST'])
def supprimer_objet(entite, ident):
    if entite not in SPECS:
        abort(404)
    exercice = request.form.get('retour_exercice') or None
    with get_db_context() as conn:
        page = _page_pour(conn, entite, ident)
    try:
        with get_db_context(commit=True) as conn:
            cc.supprimer(conn, entite, ident)
    except ERREURS_SAISIE as refus:
        return _reafficher(page, None, message_refus(refus), request.form, exercice)
    flash(f"{TITRES[entite]} supprimé(e).", 'warning')
    return _aller(('synthese', None) if entite == 'copropriete' else page, exercice)

@bp.route('/<int:id_copro>/tantiemes', methods=['POST'])
def tantiemes(id_copro):
    with get_db_context() as conn:
        lots = cc._requete(conn, "SELECT id_lot, numero_lot FROM copro_lots WHERE id_copro = ?", (id_copro,))
        cles = cc._requete(conn, "SELECT id_cle, libelle FROM copro_cles WHERE id_copro = ?", (id_copro,))
        if cc._ligne(conn, 'copro_coproprietes', 'id_copro', id_copro) is None:
            abort(404)
    brut = {f"t_{l['id_lot']}_{c['id_cle']}": (request.form.get(f"t_{l['id_lot']}_{c['id_cle']}") or '').strip()
            for l in lots for c in cles}
    manquants = [f"lot {l['numero_lot']} × {c['libelle']}" for l in lots for c in cles
                 if brut[f"t_{l['id_lot']}_{c['id_cle']}"] == '']
    try:
        if manquants:
            raise CoproInvalide("Saisie explicite requise pour chaque lot et chaque clé (0 est autorisé) ; il manque : "
                                + ', '.join(manquants[:8]) + ('…' if len(manquants) > 8 else '') + '.')
        with get_db_context(commit=True) as conn:
            for l in lots:
                for c in cles:
                    cc.definir_tantiemes(conn, l['id_lot'], c['id_cle'], 0)
            for l in lots:
                for c in cles:
                    cc.definir_tantiemes(conn, l['id_lot'], c['id_cle'], brut[f"t_{l['id_lot']}_{c['id_cle']}"])
    except ERREURS_SAISIE as refus:
        return _page_copro(id_copro, 422, erreur=message_refus(refus), form_erreur='tantiemes', valeurs=brut)
    flash('Tantièmes enregistrés.', 'success')
    return redirect(url_for('copro.base_calcul', id_copro=id_copro))

@bp.route('/exercice/<int:id_exercice>/budget', methods=['POST'])
def budget_exercice(id_exercice):
    with get_db_context() as conn:
        exo = cc._ligne(conn, 'copro_exercices', 'id_exercice', id_exercice)
        if exo is None:
            abort(404)
        cles = cc._requete(conn, "SELECT id_cle, libelle FROM copro_cles WHERE id_copro = ?", (exo['id_copro'],))
    brut = {}
    for c in cles:
        for prefixe in ('vote', 'reel', 'produits'):
            brut[f"{prefixe}_{c['id_cle']}"] = (request.form.get(f"{prefixe}_{c['id_cle']}") or '').strip()

    def montant(cle, libelle):
        texte = brut[cle]
        if texte == '':
            return None
        valeur = montant_saisi_en_centimes(texte)
        if valeur is None:
            raise CoproInvalide(f"{libelle} : montant illisible (saisissez par exemple 1 234,56).")
        return valeur
    try:
        with get_db_context(commit=True) as conn:
            for c in cles:
                k = c['id_cle']
                vote, reel = montant(f"vote_{k}", f"Budget voté ({c['libelle']})"), montant(f"reel_{k}", f"Charges réelles ({c['libelle']})")
                produits = montant(f"produits_{k}", f"Produits ({c['libelle']})")
                if vote is None and reel is None and produits is None:
                    cc.retirer_budget_ligne(conn, id_exercice, k)
                elif vote is None:
                    raise CoproInvalide(f"Budget voté à renseigner pour la clé « {c['libelle']} » (0 est autorisé).")
                else:
                    cc.definir_budget_ligne(conn, id_exercice, k, vote, reel, produits or 0)
    except ERREURS_SAISIE as refus:
        return _page_copro(exo['id_copro'], 422, erreur=message_refus(refus), form_erreur=f'budget_{id_exercice}', valeurs=brut)
    flash('Budget enregistré.', 'success')
    return redirect(url_for('copro.base_calcul', id_copro=exo['id_copro']))

@bp.route('/travaux/<int:id_travaux>/echeance', methods=['POST'])
def echeance(id_travaux):
    with get_db_context() as conn:
        tr = cc._ligne(conn, 'copro_travaux', 'id_travaux', id_travaux)
    if tr is None:
        abort(404)
    brut = {k: request.form.get(k, '') for k in ('rang', 'date_exigibilite', 'fraction')}
    try:
        morceaux = brut['fraction'].replace(' ', '').split('/')
        if len(morceaux) != 2 or not all(re.fullmatch(r'[0-9]+', m) for m in morceaux):
            raise CoproInvalide("Fraction illisible : saisissez-la sous la forme 1/3.")
        with get_db_context(commit=True) as conn:
            cc.definir_echeance(conn, id_travaux, brut['rang'], brut['date_exigibilite'], int(morceaux[0]), int(morceaux[1]))
    except ERREURS_SAISIE as refus:
        return _page_copro(tr['id_copro'], 422, erreur=message_refus(refus), form_erreur=f'echeance_{id_travaux}', valeurs=brut)
    flash('Échéance enregistrée.', 'success')
    return redirect(url_for('copro.base_calcul', id_copro=tr['id_copro']))

@bp.route('/travaux/<int:id_travaux>/echeance/<int:rang>/supprimer', methods=['POST'])
def echeance_supprimer(id_travaux, rang):
    with get_db_context() as conn:
        tr = cc._ligne(conn, 'copro_travaux', 'id_travaux', id_travaux)
    if tr is None:
        abort(404)
    try:
        with get_db_context(commit=True) as conn:
            cc.retirer_echeance(conn, id_travaux, rang)
    except ERREURS_SAISIE as refus:
        return _page_copro(tr['id_copro'], 422, erreur=message_refus(refus))
    flash('Échéance supprimée.', 'warning')
    return redirect(url_for('copro.base_calcul', id_copro=tr['id_copro']))

@bp.route('/piece/lier', methods=['POST'])
def piece_lier():
    return _piece(lier=True)

@bp.route('/piece/delier', methods=['POST'])
def piece_delier():
    return _piece(lier=False)

def _piece(lier):
    objet = request.form.get('objet', '')
    if objet not in OBJETS_PIECE:
        abort(404)
    ident = _entier_ou_404(request.form.get('id_objet'))
    role = (request.form.get('role') or '').strip()
    document = (request.form.get('id_document') or '').strip()
    exercice = request.form.get('retour_exercice') or None
    with get_db_context() as conn:
        page = _page_pour(conn, OBJETS_PIECE[objet], ident)
    try:
        with get_db_context(commit=True) as conn:
            if lier:
                cc.lier_piece(conn, objet, ident, role, document)
            else:
                cc.delier_piece(conn, objet, ident, role, document)
    except ERREURS_SAISIE as refus:
        return _reafficher(page, None, message_refus(refus), request.form, exercice)
    flash('Pièce reliée.' if lier else 'Pièce déliée.', 'success' if lier else 'warning')
    return _aller(page, exercice)
