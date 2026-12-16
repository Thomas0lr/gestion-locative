"""Documentation retirée de la version publique."""
from flask import render_template, request, redirect, url_for, flash, abort
from services.navigation_unifiee import est_navigation_unifiee, reponse_navigation
from services.carte_interne import est_carte_interne, refus_carte_interne
from routes.locatif._vues_contextuelles import render_operations, perimetre_dossiers, flash_resultat_a_verifier
from database import (
    get_revision_locataires, get_locataire_pour_avis,
    get_baux_a_renouveler, renouveler_bail_tacite, avertissement_decence_reconduction,
    get_indices_irl, enregistrer_action, fetchone,
    verifier_encadrement_loyer, get_locataires,
    upsert_provenance_champ,
)
from db.loyers import (
    revision_bloquee_dpe, _normaliser_classe_dpe,
    DPE_GEL_TEXTE, get_cap_irl_info,
)
from helpers import safe_int, safe_float, generer_pdf_depuis_template, euros_to_cents
import logging, sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import re
import uuid
from db.core import get_db_context
from db.revision_irl import est_regime_commercial
from db.deduction_loi import est_mobilite, MESSAGE_REVISION_MOBILITE
from db.indexation_commerciale import (
    MOTIF_REFUS_REVISION, MOTIF_LETTRE_BLOQUEE, RefusRevisionCommerciale,
)
from . import bp

def _flash_cap_irl_temporaire(nb_plafonnes):
    """Documentation retirée de la version publique."""
    if nb_plafonnes:
        flash(f'{nb_plafonnes} calcul(s) commercial(aux) utilisent encore le plafonnement historique : '
              'contrôle ILC/ILAT distinct en cours (A2c).', 'warning')

def _dpe_bloque_locataire(id_locataire, variation_pct):
    """Documentation retirée de la version publique."""
    row = fetchone(
        """
        SELECT b.dpe_classe, b.regime_location
        FROM locataires l
        LEFT JOIN biens b ON l.id_bien_affecte = b.id_bien
        WHERE l.id_locataire = ?
        """,
        (id_locataire,),
    )
    if not row:
        return False, ''
    dpe = _normaliser_classe_dpe(row.get('dpe_classe'))
    is_commercial = est_regime_commercial(row.get('regime_location'))
    try:
        var = float(variation_pct) if variation_pct not in (None, '') else None
    except (TypeError, ValueError):
        var = None
    return revision_bloquee_dpe(dpe, var, is_commercial), dpe

_CHAMPS_PROVENANCE_REVISION = ("loyer_hc_indexe", "date_derniere_revision")

def _centimes_revision(valeur):
    """Documentation retirée de la version publique."""
    try:
        montant = Decimal(str(valeur))
        if not montant.is_finite() or montant != montant.to_integral_value() or montant <= 0:
            raise ValueError('Le loyer doit être un montant positif en centimes entiers.')
        return int(montant)
    except InvalidOperation as exc:
        raise ValueError('Montant de loyer invalide.') from exc

class RefusSoumissionRevision(ValueError):
    """Documentation retirée de la version publique."""

class _ResultatRevision(tuple):
    def __new__(cls, valeurs, rejoue=False):
        resultat = tuple.__new__(cls, valeurs)
        resultat.rejoue = rejoue
        return resultat

def _enregistrer_revision_atomique(valeurs, soumission=None):
    """Documentation retirée de la version publique."""
    valeurs = list(valeurs)
    id_locataire, jour = valeurs[:2]
    nouveau = _centimes_revision(valeurs[3])
    date.fromisoformat(jour)

    contenu = json.dumps(valeurs[:2] + [nouveau] + valeurs[5:], ensure_ascii=False)
    with get_db_context(commit=True) as conn:
        conn.execute('BEGIN IMMEDIATE')
        if soumission:
            precedente = conn.execute('SELECT * FROM soumissions_revision WHERE jeton=?', (soumission,)).fetchone()
            if precedente:
                if precedente['contenu'] != contenu:
                    raise RefusSoumissionRevision('Cette demande de révision est déjà enregistrée avec d’autres données. Ouvrez un nouveau formulaire.')
                historique = conn.execute('SELECT ancien_loyer,nouveau_loyer,variation_pct FROM historique_revisions WHERE id_revision=?',
                                          (precedente['id_revision'],)).fetchone()
                if not historique:
                    raise ValueError('Historique de la révision introuvable ; vérifier les données avant toute nouvelle saisie.')
                return _ResultatRevision(historique, rejoue=True)
        loc = conn.execute('''SELECT l.loyer_hc_indexe,l.loyer_hc_bail,b.dpe_classe,b.regime_location
            FROM locataires l LEFT JOIN biens b ON b.id_bien=l.id_bien_affecte
            WHERE l.id_locataire=?''', (id_locataire,)).fetchone()
        if not loc:
            raise ValueError('Locataire introuvable.')
        if est_regime_commercial(loc['regime_location']):

            raise RefusRevisionCommerciale(MOTIF_REFUS_REVISION)
        if est_mobilite(loc['regime_location']):

            raise ValueError(MESSAGE_REVISION_MOBILITE)
        ancien = _centimes_revision(loc['loyer_hc_indexe'] or loc['loyer_hc_bail'])
        variation = float((Decimal(nouveau) / Decimal(ancien) - 1) * 100)
        dpe = _normaliser_classe_dpe(loc['dpe_classe'])
        if revision_bloquee_dpe(dpe, variation, est_regime_commercial(loc['regime_location'])):
            raise ValueError(f'Révision à la hausse refusée : DPE {dpe}. {DPE_GEL_TEXTE}')
        manuel = valeurs[5] == 'MANUEL'
        if not manuel and not est_regime_commercial(loc['regime_location']):
            raise ValueError('À vérifier : utilisez l’aperçu IRL habitation et ses références vérifiées.')
        dernier = conn.execute('SELECT MAX(date_revision) FROM historique_revisions WHERE id_locataire=?'
                               + ('' if manuel else " AND indice != 'MANUEL'"), (id_locataire,)).fetchone()[0]
        if dernier and (jour < dernier if manuel else jour <= dernier):
            raise ValueError('Une révision existe déjà à cette date ou à une date ultérieure.')
        valeurs[2:5] = [ancien, nouveau, variation]
        historique = conn.execute('''INSERT INTO historique_revisions
            (id_locataire,date_revision,ancien_loyer,nouveau_loyer,variation_pct,indice,
             trimestre_ref,irl_ref,trimestre_nouveau,irl_nouveau,plafonne,loyer_max_legal)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''', valeurs)
        conn.execute('''UPDATE locataires SET loyer_hc_indexe=?,variation_pct=?,trimestre_irl_ref=?,
            date_derniere_revision=? WHERE id_locataire=?''',
            (nouveau, variation, valeurs[8], jour, id_locataire))
        if soumission:
            conn.execute('INSERT INTO soumissions_revision(jeton,contenu,id_revision) VALUES (?,?,?)',
                         (soumission, contenu, historique.lastrowid))
    return _ResultatRevision((ancien, nouveau, variation))

def _reference_derniere_revision(id_locataire, date_revision):
    row = fetchone(
        """
        SELECT id_revision
        FROM historique_revisions
        WHERE id_locataire=? AND date_revision=?
        ORDER BY id_revision DESC
        LIMIT 1
        """,
        (id_locataire, date_revision),
    )
    if row and row.get('id_revision') is not None:
        return f"historique_revisions:{row['id_revision']}"
    return f"revision:{date_revision}"

def _marquer_provenance_revision(id_locataire, date_revision, variation_pct):
    source_reference = _reference_derniere_revision(id_locataire, date_revision)
    try:
        variation = float(variation_pct or 0)
    except (TypeError, ValueError):
        variation = 0.0
    source_details = f"Revision IRL du {date_revision} ({variation:+.2f} %)"
    for champ in _CHAMPS_PROVENANCE_REVISION:
        upsert_provenance_champ(
            'locataire',
            id_locataire,
            champ,
            'calcul_indexation',
            source_reference,
            source_details,
        )

def _try_marquer_provenance_revision(id_locataire, date_revision, variation_pct):
    try:
        _marquer_provenance_revision(id_locataire, date_revision, variation_pct)
    except Exception as exc:
        logging.warning(
            "Provenance revision non mise a jour pour locataire %s: %s",
            id_locataire,
            exc,
        )

def _est_habitation_irl(id_locataire):
    row = fetchone('''SELECT b.regime_location FROM locataires l
        LEFT JOIN biens b ON b.id_bien=l.id_bien_affecte WHERE l.id_locataire=?''', (id_locataire,))
    if not row:
        abort(404)
    return not est_regime_commercial(row['regime_location'])

def _bail_commercial(id_locataire):
    """Documentation retirée de la version publique."""
    row = fetchone('''SELECT b.regime_location FROM locataires l
        LEFT JOIN biens b ON b.id_bien=l.id_bien_affecte WHERE l.id_locataire=?''', (id_locataire,))
    return bool(row) and est_regime_commercial(row['regime_location'])

def _bail_mobilite(id_locataire):
    """Documentation retirée de la version publique."""
    row = fetchone('''SELECT b.regime_location FROM locataires l
        LEFT JOIN biens b ON b.id_bien=l.id_bien_affecte WHERE l.id_locataire=?''', (id_locataire,))
    return bool(row) and est_mobilite(row['regime_location'])

def _appliquer_irl_habitation(id_locataire, empreinte):
    from db.revision_irl import appliquer_revision
    with get_db_context(commit=True) as conn:
        conn.execute('BEGIN IMMEDIATE')
        return appliquer_revision(conn, id_locataire, empreinte)

def _enregistrer_indice_verifie(form, ip=''):
    """Documentation retirée de la version publique."""
    territoire = form.get('territoire')
    trimestre = form.get('trimestre')
    annee = int(form.get('annee', ''))
    valeur = Decimal(form.get('valeur', '').replace(',', '.'))
    publication = date.fromisoformat(form.get('publie_le', ''))
    source = form.get('source', '').strip()
    from urllib.parse import urlparse
    from db.revision_irl import TERRITOIRES
    if (territoire not in TERRITOIRES or trimestre not in ('T1','T2','T3','T4')
            or not 2000 <= annee <= date.today().year
            or not valeur.is_finite() or valeur <= 0 or valeur.as_tuple().exponent < -2
            or publication > date.today()
            or (publication.year, publication.month) <= (annee, int(trimestre[1]) * 3)
            or urlparse(source).hostname not in ('www.insee.fr', 'insee.fr')
            or urlparse(source).scheme != 'https'
            or form.get('verifie') != '1'):
        raise ValueError('Indice refusé : complétez territoire, publication et vérification INSEE.')
    with get_db_context(commit=True) as conn:
        precedent = conn.execute('''SELECT valeur,publie_le,source FROM series_irl_verifiees
            WHERE territoire=? AND trimestre=? AND annee=?''', (territoire,trimestre,annee)).fetchone()
        conn.execute('''INSERT INTO series_irl_verifiees VALUES (?,?,?,?,?,?,1)
            ON CONFLICT(territoire,trimestre,annee) DO UPDATE SET
            valeur=excluded.valeur,publie_le=excluded.publie_le,source=excluded.source,verifie=1''',
            (territoire,trimestre,annee,str(valeur),publication.isoformat(),source))

    enregistrer_action('revision_irl_indice', 'indice_irl', f'{territoire}-{trimestre}-{annee}',
        f'Indice IRL {TERRITOIRES[territoire][1]} {trimestre}-{annee} saisi : {valeur} (publication INSEE du {publication.isoformat()}).'
        + (' Remplace une valeur déjà vérifiée.' if precedent else ''),
        detail_avant=(f'{precedent[0]} ({precedent[1]}, {precedent[2]})' if precedent else ''),
        detail_apres=f'{valeur} ({publication.isoformat()}, {source})', ip_source=ip)

@bp.route('/revision/indice-verifie', methods=['POST'])
def revision_indice_verifie():
    """Documentation retirée de la version publique."""
    try:
        _enregistrer_indice_verifie(request.form, request.remote_addr)
        flash('Indice territorial vérifié enregistré. Rechargez les aperçus avant d’appliquer une révision.', 'success')
    except (ValueError, InvalidOperation) as exc:
        flash(str(exc) if isinstance(exc, ValueError) and str(exc).startswith('Indice refusé') else
              'Indice refusé : complétez territoire, trimestre, année, valeur, publication, lien INSEE et vérification.', 'danger')
    return redirect(url_for('locatif.revision_liste'))

@bp.route('/revision/<id_locataire>/references', methods=['GET', 'POST'])
def revision_references_irl(id_locataire):
    from db import revision_irl
    from db.revision_irl import TERRITOIRES, valider_dates_bail
    loc = get_locataire_pour_avis(id_locataire)
    if not loc or not _est_habitation_irl(id_locataire):
        abort(404)
    champs = ('clause', 'territoire', 'trimestre', 'premiere_echeance',
              'premiere_annee_indice', 'date_contrat_regime', 'date_demande', 'source_contrat', 'source_notification')
    if request.method == 'POST':
        try:
            if request.form.get('operation') == 'indice':
                _enregistrer_indice_verifie(request.form, request.remote_addr)
                flash('Indice territorial vérifié enregistré. Les aperçus précédents doivent être rechargés.', 'success')
            else:
                valeurs = [request.form.get(k, '').strip() for k in champs]
                valeurs[0] = int(valeurs[0]) if valeurs[0] in ('0', '1') else None
                if valeurs[1] and valeurs[1] not in TERRITOIRES:
                    raise ValueError('Territoire invalide.')
                if valeurs[2] and valeurs[2] not in ('T1','T2','T3','T4'):
                    raise ValueError('Trimestre invalide.')
                valeurs[4] = int(valeurs[4]) if valeurs[4] else None
                for i in (3,5,6):
                    if valeurs[i]:
                        date.fromisoformat(valeurs[i])

                ancien_renouv = (loc.get('date_dernier_renouvellement') or '').strip()
                ancienne_exp = (loc.get('date_expiration_bail') or '').strip()
                nouveau_renouv = (request.form['date_dernier_renouvellement'].strip()
                                  if 'date_dernier_renouvellement' in request.form else ancien_renouv)
                nouvelle_exp = (request.form['date_expiration_bail'].strip()
                                if 'date_expiration_bail' in request.form else ancienne_exp)
                valider_dates_bail(loc.get('date_entree_bail'), ancien_renouv, ancienne_exp,
                                   nouveau_renouv, nouvelle_exp, revision_irl.aujourdhui())
                dates_bail_changees = (nouveau_renouv, nouvelle_exp) != (ancien_renouv, ancienne_exp)
                with get_db_context(commit=True) as conn:
                    if dates_bail_changees:
                        conn.execute('UPDATE locataires SET date_dernier_renouvellement=?, date_expiration_bail=? '
                                     'WHERE id_locataire=?', (nouveau_renouv, nouvelle_exp, id_locataire))
                    conn.execute('''INSERT INTO contrats_revision_irl
                        (id_locataire,clause,territoire,trimestre,premiere_echeance,premiere_annee_indice,
                         date_contrat_regime,date_demande,source_contrat,source_notification)
                        VALUES (?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(id_locataire) DO UPDATE SET clause=excluded.clause,
                        territoire=excluded.territoire,trimestre=excluded.trimestre,
                        premiere_echeance=excluded.premiere_echeance,
                        premiere_annee_indice=excluded.premiere_annee_indice,
                        date_contrat_regime=excluded.date_contrat_regime,
                        date_demande=excluded.date_demande,source_contrat=excluded.source_contrat,
                        source_notification=excluded.source_notification''',
                        (id_locataire,*valeurs))
                if dates_bail_changees:
                    enregistrer_action('modification', 'locataire', id_locataire,
                        'Dates du bail corrigées dans « Références du bail / série INSEE » '
                        '(dernière reconduction, expiration).',
                        detail_avant=f"dernier_renouvellement={ancien_renouv or '(vide)'}, expiration={ancienne_exp or '(vide)'}",
                        detail_apres=f"dernier_renouvellement={nouveau_renouv or '(vide)'}, expiration={nouvelle_exp or '(vide)'}",
                        ip_source=request.remote_addr)
                flash('Références enregistrées ; contrôlez le calcul avant application.', 'success')
            return redirect(url_for('locatif.revision_liste'))
        except (ValueError, InvalidOperation) as exc:
            flash(str(exc), 'danger')
    loc = get_locataire_pour_avis(id_locataire)
    contrat = fetchone('SELECT * FROM contrats_revision_irl WHERE id_locataire=?', (id_locataire,)) or {}
    return render_template('revision_references_irl.html', loc=loc, contrat=contrat, territoires=TERRITOIRES,
                           libelle_renouvellement=revision_irl.LIBELLE_DERNIER_RENOUVELLEMENT,
                           libelle_expiration=revision_irl.LIBELLE_EXPIRATION_BAIL,
                           libelle_date_regime=revision_irl.LIBELLE_DATE_REGIME)

@bp.app_template_global()
def pme_inconnue_commerciale(id_locataire):
    """Documentation retirée de la version publique."""
    from db import indexation_commerciale as ic
    try:
        with get_db_context() as conn:
            return ic.etat_commercial(conn, id_locataire, revision_irl_aujourdhui())['pme_inconnu']
    except sqlite3.Error:
        logging.warning('Pastille PME : lecture impossible pour %s', id_locataire, exc_info=True)
        return False

def revision_irl_aujourdhui():
    from db import revision_irl
    return revision_irl.aujourdhui()

@bp.route('/revision/<id_locataire>/references-commerciales', methods=['GET', 'POST'])
def revision_references_commerciales(id_locataire):
    """Documentation retirée de la version publique."""
    from db import indexation_commerciale as ic
    from db import revision_irl
    loc = get_locataire_pour_avis(id_locataire)
    if not loc or not _bail_commercial(id_locataire):
        abort(404)
    saisie = None
    if request.method == 'POST':
        try:
            jour = revision_irl.aujourdhui()
            valeurs = ic.valider_references(request.form, jour)
            with get_db_context(commit=True) as conn:
                ic.enregistrer_references(conn, id_locataire, valeurs, request.remote_addr, jour)
                enregistrees = ic.lire_references(conn, id_locataire)
                ic.enregistrer_pme(conn, id_locataire, ic.echeances_fenetre_pme(enregistrees), request.form,
                                   request.remote_addr)
            flash('Références du bail commercial enregistrées.', 'success')
            return redirect(url_for('locatif.revision_references_commerciales', id_locataire=id_locataire))
        except ic.ReferencesInvalides as exc:
            flash(str(exc), 'danger')
            saisie = ic.champs_formulaire(form=request.form)
    with get_db_context() as conn:
        references = ic.lire_references(conn, id_locataire)
        echeances = ic.echeances_pme_avec_statut(conn, id_locataire, references)
        pieces = ic.documents_du_locataire(conn, id_locataire)
        serie = ic.lire_serie(conn)
    if saisie is None:
        saisie = ic.champs_formulaire(references)
    else:

        for e in echeances:
            if request.form.get('pme_statut__' + e['date']) in ic.STATUTS_PME:
                e['statut'] = request.form['pme_statut__' + e['date']]
            if 'pme_piece__' + e['date'] in request.form:
                e['id_document'] = request.form['pme_piece__' + e['date']] or None
            if 'pme_note__' + e['date'] in request.form:
                e['note'] = request.form['pme_note__' + e['date']].strip()
    return render_template('revision_references_commerciales.html', loc=loc, references=references or {},
                           champs=saisie, echeances=echeances, pieces=pieces, nb_serie=len(serie),
                           motif_triennale=ic.motif_triennale(references),
                           pme_inconnu_triennale=ic.triennale_pme_a_preciser(references),
                           types=ic.TYPES_INDEXATION, unites=ic.UNITES, trimestres=ic.TRIMESTRES,
                           indices=ic.INDICES, libelles_pme=ic.LIBELLES_PME,
                           pme_inconnu=any(e['statut'] == 'inconnu' for e in echeances)
                           or ic.triennale_pme_a_preciser(references))

def _donnees_lettre_irl(id_locataire):
    """Documentation retirée de la version publique."""
    if not _est_habitation_irl(id_locataire):
        return None
    from db.revision_irl import calculer_revision, TERRITOIRES
    with get_db_context() as conn:
        params = [id_locataire]
        filtre = ''
        if request.args.get('id_revision'):
            filtre = ' AND h.id_revision=?'
            params.append(request.args['id_revision'])
        historique = conn.execute('''SELECT h.*,p.contenu FROM historique_revisions h
            LEFT JOIN preuves_revision_irl p ON p.id_revision=h.id_revision
            WHERE h.id_locataire=?''' + filtre + ' ORDER BY h.id_revision DESC LIMIT 1', params).fetchone()
        if request.args.get('id_revision') and not historique:
            abort(404)
        if historique and historique['contenu']:
            p = json.loads(historique['contenu'])
        elif historique:
            p = dict(historique)
            p['date_effet'] = p['date_revision'] if p['indice'] == 'MANUEL' else ''
            p['territoire'] = ''
            p['serie'] = ''
        else:
            p = calculer_revision(conn, id_locataire)
    return dict(loc=get_locataire_pour_avis(id_locataire),
        ancien_loyer=p['ancien_loyer'], nouveau_loyer=p['nouveau_loyer'],
        variation_pct=p['variation_pct'], irl_ref=float(p['irl_ref'] or 0),
        irl_nouveau=float(p['irl_nouveau'] or 0), trimestre_ref=p['trimestre_ref'],
        trimestre_nouveau=p['trimestre_nouveau'], indice=p['indice'],
        date_effet=p['date_effet'],
        source_notification=p.get('source_notification', ''),
        date_demande_label=date.fromisoformat(p['date_demande']).strftime('%d/%m/%Y') if p.get('date_demande') else '',
        date_effet_label=date.fromisoformat(p['date_effet']).strftime('%d/%m/%Y') if p['date_effet'] else 'date d’effet non documentée dans cet ancien historique',
        revision_manuelle=p['indice'] == 'MANUEL', date_effet_exacte=True, territoire_irl=TERRITOIRES.get(p['territoire'], ('','non documenté'))[1],
        serie_irl=p['serie'], id_revision_doc=historique['id_revision'] if historique else None,
        today=date.today().strftime('%d/%m/%Y'))

@bp.route('/renouvellement')
def renouvellement_baux():
    """Documentation retirée de la version publique."""
    horizon = safe_int(request.args.get('horizon'), 180)
    baux = get_baux_a_renouveler(jours_horizon=horizon)

    from db.gestion import get_points_baux
    points = [p for p in get_points_baux()
              if p['code'] in ('tacite_prolongation_commerciale', 'conge_bailleur_tardif', 'fin_preavis_passee',
                               'conge_commercial', 'conge_illisible')]
    return render_template('renouvellement_baux.html', baux=baux, horizon=horizon, points=points)

@bp.route('/renouvellement/<id_locataire>/appliquer', methods=['POST'])
def renouvellement_appliquer(id_locataire):
    """Documentation retirée de la version publique."""
    try:
        nouvelle_date = renouveler_bail_tacite(id_locataire, ip_source=request.remote_addr)
    except ValueError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('locatif.renouvellement_baux'))
    if nouvelle_date:
        flash(f"Bail renouvelé tacitement jusqu'au {nouvelle_date}.", 'success')
        avertissement = avertissement_decence_reconduction(id_locataire)
        if avertissement:
            flash(avertissement, 'warning')
    else:
        flash("Impossible de renouveler ce bail : date d'expiration absente ou invalide.", 'danger')
    return redirect(url_for('locatif.renouvellement_baux'))

@bp.route('/renouvellement/appliquer-tous', methods=['POST'])
def renouvellement_appliquer_tous():
    """Documentation retirée de la version publique."""
    from db.gestion import _aujourdhui_reconduction
    baux = get_baux_a_renouveler(jours_horizon=0)
    aujourd_hui = _aujourdhui_reconduction().isoformat()
    reconduits, encore_echus, refuses = [], [], []
    for b in baux:
        if b['statut_renouvellement'] == 'expiré':
            try:
                result = renouveler_bail_tacite(b['id_locataire'], ip_source=request.remote_addr)
            except ValueError as exc:
                refuses.append((b['identite_complete'], str(exc)))
                continue
            if result:
                reconduits.append(b['identite_complete'])
                avertissement = avertissement_decence_reconduction(b['id_locataire'])
                if avertissement:
                    flash(f"{b['identite_complete']} : {avertissement}", 'warning')
                if result < aujourd_hui:
                    encore_echus.append(b['identite_complete'])
    flash(f"{len(reconduits)} bail(s) reconduit(s) d'une période" + (f" : {', '.join(reconduits)}." if reconduits else "."),
          'success')
    restants = encore_echus + [nom for nom, _motif in refuses]
    if restants:
        flash(f"{len(restants)} bail(s) RESTENT échus : {', '.join(restants)}.", 'danger')
    if encore_echus:
        flash(f"{len(encore_echus)} bail(s) reconduit(s) d'une période mais encore échus (plusieurs périodes de retard) : "
              "cliquez à nouveau.", 'warning')
    for nom, motif in refuses:
        flash(f"{nom} : {motif}", 'danger')
    return redirect(url_for('locatif.renouvellement_baux'))

@bp.route('/revision')
def revision_liste():
    locataires = get_revision_locataires()
    ids_dossiers, chemin_dossiers, filtres_dossiers = perimetre_dossiers()
    if ids_dossiers is not None:
        locataires = [l for l in locataires if l['id_locataire'] in ids_dossiers]

    nb_plafonnes_irl = 0
    for rev in locataires:
        if rev.get('plafonne_encadrement'):
            rev['alerte_encadrement'] = True
            rev['plafond_legal']      = rev.get('nouveau_loyer') or 0
            rev['depassement_revise'] = round(
                (rev.get('nouveau_loyer_avant_cap') or 0) - (rev.get('nouveau_loyer') or 0), 2
            )
        else:
            rev['alerte_encadrement'] = False
        if rev.get('plafonne_irl'):
            nb_plafonnes_irl += 1

    _flash_cap_irl_temporaire(nb_plafonnes_irl)

    nb_non_controles = sum(1 for rev in locataires if rev.get('encadrement_non_controle'))
    if nb_non_controles:
        flash(
            f"{nb_non_controles} bien(s) en zone tendue sans loyer de référence renseigné : "
            "le plafond d'encadrement ne peut pas être contrôlé. Complétez la fiche du bien.",
            'warning'
        )

    nb_dpe_bloques = sum(1 for rev in locataires if rev.get('dpe_gel_bloque'))
    if nb_dpe_bloques:
        flash(
            f"{nb_dpe_bloques} révision(s) à la hausse bloquée(s) : logement classé "
            "F ou G au DPE. Gel des loyers des passoires thermiques "
            "(art. 159 loi Climat & Résilience, art. 17-1 loi 89-462).",
            'danger'
        )
    nb_dpe_a_completer = sum(1 for rev in locataires if rev.get('dpe_non_renseigne'))
    if nb_dpe_a_completer:
        flash(
            f"{nb_dpe_a_completer} bien(s) sans DPE renseigné pour une révision à la "
            "hausse : complétez la classe DPE dans la fiche du bien pour vérifier le "
            "gel éventuel des loyers F/G (art. 159 loi Climat).",
            'warning'
        )
    cap_info = get_cap_irl_info()
    return render_operations('revision_liste.html', chemin_dossiers=chemin_dossiers, filtres_dossiers=filtres_dossiers, locataires=locataires,
                           cap_info=cap_info, dpe_gel_texte=DPE_GEL_TEXTE)

@bp.route('/revision/appliquer-tous', methods=['GET', 'POST'])
def revision_appliquer_tous():
    """Documentation retirée de la version publique."""
    all_locs = get_revision_locataires()

    eligibles = [l for l in all_locs if l.get('nouveau_loyer') is not None and not l.get('revision_forclose')]

    resultats = []
    if request.method == 'POST':
        ids_selectionnes = request.form.getlist('ids')
        today_str = date.today().isoformat()
        presents = {l['id_locataire'] for l in all_locs}
        for identifiant in set(ids_selectionnes) - presents:
            resultats.append(dict(locataire=identifiant, ok=False, id_locataire=identifiant,
                erreur='À vérifier : ce dossier n’est plus actif ou disponible.', motif='references_irl'))

        for loc in all_locs:
            if loc['id_locataire'] not in ids_selectionnes:
                continue
            if loc.get('is_commercial') or est_regime_commercial(loc.get('regime_location')):

                resultats.append(dict(locataire=loc['identite'], ok=False, ignore=True,
                    id_locataire=loc['id_locataire'], erreur=MOTIF_REFUS_REVISION, motif='commercial'))
                continue
            try:
                p = _appliquer_irl_habitation(loc['id_locataire'],
                    request.form.get('irl_empreinte_' + loc['id_locataire']))
                _try_marquer_provenance_revision(loc['id_locataire'], p['date_effet'], p['variation_pct'])
                resultats.append(dict(locataire=loc['identite'], ok=True,
                    id_locataire=loc['id_locataire'], nouveau_loyer=p['nouveau_loyer'], variation_pct=p['variation_pct'],
                    avertissement=' '.join(t for t in (p['avertissement_encadrement'], p['rappel']['texte']) if t)))
            except (ValueError, sqlite3.Error) as exc:
                message = str(exc) if isinstance(exc, ValueError) else 'Échec technique : révision non enregistrée. Rechargez avant de réessayer.'
                logging.warning('Révision IRL collective refusée pour %s : %s', loc['id_locataire'], exc)
                resultats.append(dict(locataire=loc['identite'], ok=False,
                    id_locataire=loc['id_locataire'], erreur=message, motif='references_irl'))
        nb_ok =sum(1 for r in resultats if r['ok'])
        nb_commerciaux = sum(1 for r in resultats if r.get('ignore'))
        nb_echecs = sum(1 for r in resultats if not r['ok'] and not r.get('ignore'))
        flash(f'{nb_ok} révision(s) appliquée(s) avec succès.', 'success')
        if nb_commerciaux:
            flash(f"{nb_commerciaux} bail(s) commercial(aux) ignoré(s) : {MOTIF_REFUS_REVISION}", 'warning')
        if nb_echecs:
            flash(
                f"{nb_echecs} révision(s) n'ont pas pu être appliquées "
                "(voir le détail par ligne ci-dessous : cause et action).",
                'warning'
            )

        nb_plafonnes_irl = sum(
            1 for loc in eligibles
            if loc['id_locataire'] in ids_selectionnes and loc.get('plafonne_irl')
        )
        _flash_cap_irl_temporaire(nb_plafonnes_irl)

        all_locs = get_revision_locataires()
        eligibles = [l for l in all_locs if l.get('nouveau_loyer') is not None and not l.get('revision_forclose')]

    return render_operations('revision_appliquer_tous.html',
                           eligibles=eligibles, resultats=resultats)

@bp.route('/revision/manuelle', methods=['GET', 'POST'])
def revision_manuelle():
    """Documentation retirée de la version publique."""
    locataires = get_locataires('Actif')
    from db.revision_irl import indices_pour_saisie_manuelle
    indices    = indices_pour_saisie_manuelle(get_indices_irl())
    today_iso  = date.today().isoformat()

    pre_loc      = request.args.get('locataire', '')
    pre_irl_ref  = request.args.get('irl_ref', '')
    pre_irl_nouv = request.args.get('irl_nouveau', '')
    pre_loyer    = request.args.get('loyer', '')
    pre_date     = request.args.get('date_revision', '')

    etat_saisie = 'propre'
    lien_references_commerciales = ''
    if request.method == 'POST':
        etat_saisie = 'refus'
        f              = request.form
        id_loc         = f.get('id_locataire', '').strip()
        irl_ref_cle    = f.get('irl_ref_cle', '').strip()
        irl_nouv_cle   = f.get('irl_nouveau_cle', '').strip()
        nouveau_loyer  = f.get('nouveau_loyer', '').strip()
        date_revision  = f.get('date_revision', today_iso).strip() or today_iso
        soumission_revision = f.get('soumission_revision', '')

        pre_loc, pre_irl_ref, pre_irl_nouv = id_loc, irl_ref_cle, irl_nouv_cle
        pre_loyer, pre_date = nouveau_loyer, date_revision

        if not id_loc:
            flash('Locataire obligatoire.', 'danger')
        elif _bail_commercial(id_loc):

            flash(MOTIF_REFUS_REVISION, 'danger')
            lien_references_commerciales = url_for('locatif.revision_references_commerciales', id_locataire=id_loc)
        elif _bail_mobilite(id_loc):

            flash(MESSAGE_REVISION_MOBILITE, 'danger')
        else:
            nouveau_loyer_val = euros_to_cents(nouveau_loyer) if nouveau_loyer else None
            if not re.fullmatch(r'[0-9a-f]{32}', soumission_revision):
                flash('Le formulaire de révision a expiré. Rechargez-le avant de confirmer la révision.', 'danger')
                nouveau_loyer_val = None
            if nouveau_loyer_val is None or nouveau_loyer_val <= 0:
                flash("Le nouveau loyer doit être supérieur à zéro.", "danger")
                nouveau_loyer_val = None

            if nouveau_loyer_val is not None:
                loc_enc_data = next((l for l in locataires if l['id_locataire'] == id_loc), None)

                if loc_enc_data and loc_enc_data.get('id_bien_affecte') and _est_habitation_irl(id_loc):
                    enc = verifier_encadrement_loyer(loc_enc_data['id_bien_affecte'])
                    if enc and enc.get('zone_tendue'):
                        plafond = int(enc.get('loyer_max_legal') or 0)
                        if plafond <= 0:
                            flash("Bien en zone tendue sans loyer de référence renseigné : "
                                  "le plafonnement légal ne peut pas être contrôlé. "
                                  "Renseignez le loyer de référence dans la fiche du bien.", 'warning')
                        elif nouveau_loyer_val > plafond:
                            ecart = nouveau_loyer_val - plafond
                            if f.get('confirme_depassement') != '1':
                                etat_saisie = 'confirmation'
                                flash(
                                    f"Le loyer proposé ({nouveau_loyer_val / 100:.2f} €) dépasse le plafond "
                                    f"d'encadrement ({plafond / 100:.2f} €) de {ecart / 100:.2f} €/mois. "
                                    "Pour l'appliquer malgré tout (complément de loyer, dérogation), "
                                    "cochez « Appliquer malgré le dépassement » puis revalidez.", 'danger'
                                )
                                nouveau_loyer_val = None
                            else:
                                flash(
                                    f"Dépassement d'encadrement appliqué après confirmation : "
                                    f"{nouveau_loyer_val / 100:.2f} € (plafond {plafond / 100:.2f} €, "
                                    f"écart {ecart / 100:.2f} €/mois).", 'warning'
                                )
                                enregistrer_action(
                                    'revision_depassement_encadrement', 'locataire', id_loc,
                                    f"Révision manuelle au-dessus du plafond d'encadrement : "
                                    f"{nouveau_loyer_val} cents (plafond {plafond} cents), "
                                    f"confirmée par le bailleur.",
                                )

            if nouveau_loyer_val is not None:
                try:

                    def _trimestre(cle):
                        parts = cle.split('-')
                        if len(parts) >= 3:
                            return '-'.join(parts[1:3])
                        return cle
                    trimestre_new = _trimestre(irl_nouv_cle) if irl_nouv_cle else ''

                    irl_ref_val  = next((i['valeur'] for i in indices if i['cle'] == irl_ref_cle), None)
                    irl_nouv_val = next((i['valeur'] for i in indices if i['cle'] == irl_nouv_cle), None)
                    variation_pct = 0.0
                    if irl_ref_val and irl_nouv_val and irl_ref_val != 0:
                        variation_pct = round((irl_nouv_val / irl_ref_val - 1) * 100, 4)

                    if variation_pct and abs(variation_pct) > 5:
                        flash(
                            f"Attention : la variation de {variation_pct:+.2f} % dépasse 5 %. "
                            f"Vérifiez la conformité avec l'indice IRL officiel.",
                            'warning'
                        )

                    _loyer_actuel_base = None
                    _loc_row = next((l for l in locataires if l['id_locataire'] == id_loc), None)
                    if _loc_row is not None:
                        _loyer_actuel_base = (
                            _loc_row['loyer_hc_indexe']
                            if _loc_row['loyer_hc_indexe'] else _loc_row['loyer_hc_bail']
                        ) or 0
                    _dpe_row = fetchone(
                        "SELECT b.dpe_classe, b.regime_location FROM locataires l "
                        "LEFT JOIN biens b ON l.id_bien_affecte = b.id_bien "
                        "WHERE l.id_locataire=?",
                        (id_loc,),
                    )
                    _dpe_classe_man = _normaliser_classe_dpe(_dpe_row.get('dpe_classe')) if _dpe_row else ''
                    _is_commercial_man = (
                        est_regime_commercial(_dpe_row.get('regime_location'))
                        if _dpe_row else False
                    )

                    _var_effective = None
                    if _loyer_actuel_base is not None:
                        _var_effective = 1.0 if nouveau_loyer_val > _loyer_actuel_base else -1.0
                    if revision_bloquee_dpe(_dpe_classe_man, _var_effective, _is_commercial_man):
                        flash(
                            f"Révision à la hausse refusée : le logement est classé "
                            f"{_dpe_classe_man} au DPE. {DPE_GEL_TEXTE}",
                            'danger'
                        )
                        enregistrer_action(
                            'revision_bloquee_dpe', 'locataire', id_loc,
                            f"Révision manuelle à la hausse bloquée (DPE {_dpe_classe_man}, "
                            "gel art. 159 loi Climat).",
                            ip_source=request.remote_addr,
                        )

                        if est_navigation_unifiee():
                            return reponse_navigation('refus', messages=[f'Révision à la hausse refusée : le logement est classé {_dpe_classe_man} au DPE. {DPE_GEL_TEXTE}'])
                        if est_carte_interne():
                            return refus_carte_interne(
                                'revision_manuelle-' + url_for('locatif.revision_manuelle'),
                                url_for('locatif.revision_manuelle'),
                                f'Révision à la hausse refusée : le logement est classé {_dpe_classe_man} au DPE. {DPE_GEL_TEXTE}')
                        return redirect(url_for('locatif.revision_liste'))

                    if (irl_ref_val and irl_nouv_val and irl_ref_val != 0
                            and _loyer_actuel_base):
                        _loyer_theorique = _loyer_actuel_base * (irl_nouv_val / irl_ref_val)
                        if _loyer_theorique > 0:
                            _ecart_rel = abs(nouveau_loyer_val - _loyer_theorique) / _loyer_theorique
                            if _ecart_rel > 0.10:
                                flash(
                                    f"Attention : le loyer saisi ({nouveau_loyer_val / 100:.2f} €) "
                                    f"s'écarte de {_ecart_rel * 100:.0f} % du loyer théorique calculé "
                                    f"({_loyer_theorique / 100:.2f} € = "
                                    f"{_loyer_actuel_base / 100:.2f} € × "
                                    f"{irl_nouv_val:.2f} ÷ {irl_ref_val:.2f}). "
                                    "Vérifiez la saisie avant de valider.",
                                    'warning'
                                )

                    _der_man = fetchone(
                        "SELECT MAX(date_revision) AS dr FROM historique_revisions "
                        "WHERE id_locataire=?",
                        (id_loc,)
                    )
                    _derniere_man = _der_man['dr'] if _der_man else None
                    if _derniere_man and date_revision < _derniere_man:
                        flash(
                            f"La date de révision ({date_revision}) ne peut pas être "
                            f"antérieure à la dernière révision enregistrée "
                            f"({_derniere_man}).",
                            'danger'
                        )
                        if est_navigation_unifiee():
                            return reponse_navigation('refus', messages=[f'La date de révision ({date_revision}) ne peut pas être antérieure à la dernière révision enregistrée ({_derniere_man}).'])
                        if est_carte_interne():
                            return refus_carte_interne(
                                'revision_manuelle-' + url_for('locatif.revision_manuelle'),
                                url_for('locatif.revision_manuelle'),
                                f'La date de révision ({date_revision}) ne peut pas être antérieure à la dernière révision enregistrée ({_derniere_man}).')
                        return redirect(url_for('locatif.revision_liste'))

                    etat_saisie = 'a_verifier'
                    resultat_revision = _enregistrer_revision_atomique((
                        id_loc, date_revision, _loyer_actuel_base, nouveau_loyer_val,
                        variation_pct, 'MANUEL', _trimestre(irl_ref_cle) if irl_ref_cle else '',
                        irl_ref_val or 0, trimestre_new, irl_nouv_val or 0, 0, 0),
                        soumission=soumission_revision)
                    _loyer_actuel_base, nouveau_loyer_val, variation_pct = resultat_revision
                    if not resultat_revision.rejoue:
                        _try_marquer_provenance_revision(id_loc, date_revision, variation_pct)

                    flash(f'Révision enregistrée — loyer : {nouveau_loyer_val / 100:.2f} € '
                          f'(date : {date_revision})', 'success')

                    from urllib.parse import urlencode
                    ancien = str(_loyer_actuel_base)

                    revision_enregistree = fetchone('SELECT id_revision FROM soumissions_revision WHERE jeton=?', (soumission_revision,))
                    params = urlencode({
                        'id_revision': revision_enregistree['id_revision'],
                        'ancien_loyer':      ancien,
                        'nouveau_loyer':     nouveau_loyer_val,
                        'variation_pct':     variation_pct,
                        'irl_ref':           irl_ref_val or '',
                        'irl_nouveau':       irl_nouv_val or '',
                        'trimestre_ref':     _trimestre(irl_ref_cle) if irl_ref_cle else '',
                        'trimestre_nouveau': trimestre_new,
                        'indice':            irl_ref_cle.split('-')[0] if irl_ref_cle else 'IRL',
                    })
                    if est_navigation_unifiee():
                        return reponse_navigation('succes', url_for('locatif.revision_lettre_apercu', id_locataire=id_loc) + '?' + params)
                    return redirect(url_for('locatif.revision_lettre_apercu', id_locataire=id_loc) + '?' + params)
                except RefusSoumissionRevision as e:
                    etat_saisie = 'refus'
                    flash(str(e), 'danger')
                except sqlite3.OperationalError as e:
                    logging.error(f"Erreur base de données révision manuelle {id_loc} : {e}")
                    flash_resultat_a_verifier()
                except Exception as e:
                    logging.critical(f"Erreur inattendue révision manuelle {id_loc} : {e}", exc_info=True)
                    flash_resultat_a_verifier()

    if est_navigation_unifiee() and etat_saisie in ('refus', 'a_verifier'):
        return reponse_navigation(etat_saisie, url_for('locatif.revision_manuelle', locataire=pre_loc))
    return render_operations('revision_manuelle.html', carte_etat_saisie=etat_saisie,
                           carte_verification_url=url_for('locatif.revision_manuelle', locataire=pre_loc),
                           locataires=locataires,
                           indices=indices,
                           today_iso=today_iso,
                           pre_loc=pre_loc,
                           pre_irl_ref=pre_irl_ref,
                           pre_irl_nouv=pre_irl_nouv,
                           pre_loyer=pre_loyer,
                           lien_references_commerciales=lien_references_commerciales,
                           soumission_revision=request.form.get('soumission_revision') or uuid.uuid4().hex,
                           pre_date=pre_date)

@bp.route('/revision/<id_locataire>/appliquer', methods=['POST'])
def revision_appliquer_new(id_locataire):
    """Documentation retirée de la version publique."""
    if _est_habitation_irl(id_locataire):
        try:
            p = _appliquer_irl_habitation(id_locataire, request.form.get('irl_empreinte'))
            _try_marquer_provenance_revision(id_locataire, p['date_effet'], p['variation_pct'])
            for avertissement in (p['avertissement_encadrement'], p['rappel']['texte']):
                if avertissement:
                    flash(avertissement, 'warning')
            return redirect(url_for('locatif.revision_lettre_apercu',
                id_locataire=id_locataire, id_revision=p['id_revision']))
        except (ValueError, sqlite3.Error) as exc:
            message = str(exc) if isinstance(exc, ValueError) else 'Échec technique : révision non enregistrée. Rechargez avant de réessayer.'
            logging.warning('Révision IRL refusée pour %s : %s', id_locataire, exc)
            flash(message, 'danger')
            return redirect(url_for('locatif.revision_liste'))

    flash(MOTIF_REFUS_REVISION, 'danger')
    return redirect(url_for('locatif.revision_references_commerciales', id_locataire=id_locataire))

@bp.route('/revision/<id_locataire>/lettre')
def revision_lettre_apercu(id_locataire):
    """Documentation retirée de la version publique."""
    loc =get_locataire_pour_avis(id_locataire)
    if not loc:
        abort(404)
    if _bail_commercial(id_locataire):

        flash(MOTIF_LETTRE_BLOQUEE, 'warning')
        return redirect(url_for('locatif.revision_liste'))
    try:
        donnees_irl = _donnees_lettre_irl(id_locataire)
    except ValueError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('locatif.revision_liste'))
    return render_template('revision_lettre.html', **donnees_irl)

@bp.route('/revision/<id_locataire>/pdf')
def revision_lettre_pdf(id_locataire):
    """Documentation retirée de la version publique."""
    from flask import current_app
    from pdf_service import calculer_code_verification, html_vers_pdf, generer_qr_authenticite, get_pdf_engine

    if _bail_commercial(id_locataire):

        flash(MOTIF_LETTRE_BLOQUEE, 'warning')
        return redirect(url_for('locatif.revision_liste'))

    if not get_pdf_engine():
        flash("Aucun moteur PDF installé. Exécutez : pip install weasyprint  ou  pip install xhtml2pdf", 'danger')
        return redirect(url_for('locatif.revision_lettre_apercu', id_locataire=id_locataire))

    loc = get_locataire_pour_avis(id_locataire)
    if not loc: abort(404)
    try:
        donnees_irl = _donnees_lettre_irl(id_locataire)
    except ValueError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('locatif.revision_liste'))
    donnees_irl['mode_pdf'] = True
    donnees_qr = dict(type='revision_loyer', id_locataire=id_locataire,
        locataire=loc['identite_complete'], ancien_loyer=donnees_irl['ancien_loyer'],
        nouveau_loyer=donnees_irl['nouveau_loyer'], date_generation=datetime.now().isoformat())
    donnees_irl['qr_base64'] = generer_qr_authenticite(donnees_qr, current_app.secret_key, request.url_root.rstrip('/'))
    donnees_irl['code_verification'] = calculer_code_verification(donnees_qr, current_app.secret_key)
    return generer_pdf_depuis_template('revision_lettre.html', donnees_irl,
        'Revision_IRL_' + id_locataire + '.pdf')
