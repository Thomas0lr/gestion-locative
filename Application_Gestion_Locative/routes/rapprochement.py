"""Documentation retirée de la version publique."""
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, send_file, send_from_directory, jsonify, current_app

from database import (
    get_societes, get_biens, get_flux, get_transaction, execute, fetchall, fetchone,
    get_releve_bancaire, tenter_rapprochement_auto, get_stats_rapprochement,
    enregistrer_action, get_db, backup_db,

    get_flux_non_rapproches,

    get_suggestions_rapprochement,

    annuler_rapprochement_approx, enregistrer_rapport_import, get_rapport_import,

    journaliser_action_auto,
)
import io, csv
from helpers import (
    paginer, safe_int, safe_float, save_uploaded_file, allowed_file,
    get_base_url, envoyer_quittance_email, euros_to_cents,
    LIBELLE_PASSE_RAPPROCHEMENT, montant_fr,
)
import os, re, logging, sqlite3
from datetime import date, datetime, timedelta

from db.operations import AnnulationEchouee
from db.garde_gestes import QuestionExerciceDeclare
from services.question_exercice_declare import rendre_question_exercice_declare, textes_apres_geste
from routes.comptabilite import _vc05_cibles, _vc05_contexte, _vc05_refus as _refus_carte_banque, _vc05_incertain as _incertain_carte_banque
from urllib.parse import urlsplit, parse_qs
from services.carte_interne import est_carte_interne
from db.plancher import date_plancher
from db.core import get_db_context
from db.operations import liens_ligne_releve, points_a_verifier_banque
from markupsafe import Markup, escape
from services.navigation_unifiee import est_navigation_unifiee, reponse_navigation
from services.refus_metier import message_pour_utilisateur


def _vc05_refus(message, suffixe=''):
    return reponse_navigation('refus', messages=[message]) or _refus_carte_banque(message, suffixe)


def _vc05_incertain(retour, message=None, suffixe=''):
    return reponse_navigation('a_verifier', destination=retour, messages=[message or
        "Résultat à vérifier : consultez les mouvements enregistrés avant toute nouvelle saisie."]
    ) or _incertain_carte_banque(retour, message, suffixe)


bp = Blueprint('rapprochement', __name__)

def _vc05_retour_banque(id_societe='', id_import=''):
    """Documentation retirée de la version publique."""
    brut=request.form.get('retour_liste') or request.args.get('retour_liste') or ''
    parsed=urlsplit(brut)
    if not parsed.scheme and not parsed.netloc:
        if id_import and parsed.path == url_for('rapprochement.rapprochement_import_recap',id_import=id_import):
            return url_for('rapprochement.rapprochement_import_recap',id_import=id_import)
        if parsed.path == url_for('rapprochement.rapprochement'):
            query=parse_qs(parsed.query)
            return url_for('rapprochement.rapprochement',id_societe=id_societe,
                q=query.get('q',[''])[0], statut=query.get('statut',[''])[0],
                page=max(1,safe_int(query.get('page',['1'])[0],1)))
    return url_for('rapprochement.rapprochement',id_societe=id_societe)







def _journaliser_rapprochements_auto(resultat_rappro, id_societe):
    """Documentation retirée de la version publique."""
    details = (resultat_rappro or {}).get('details') or []
    nb_journalisees = 0
    for d in details:
        try:
            passe = d.get('passe')
            libelle_passe, _score_type = LIBELLE_PASSE_RAPPROCHEMENT.get(
                passe, (passe or 'rapprochement', None))
            montant_txt = montant_fr(d.get('montant_centimes'))
            cible = d.get('cible_libelle') or '—'
            date_op = d.get('date_operation') or ''
            if passe == 'depenses':
                description = (
                    f"Rapprochement automatique : dépense « {cible} » de {montant_txt} "
                    f"(opération du {date_op}) rapprochée avec le relevé bancaire — {libelle_passe}."
                )
                lien_url = ''
            else:
                description = (
                    f"Rapprochement automatique : paiement de {montant_txt} "
                    f"(opération du {date_op}) rapproché avec le loyer de {cible} — {libelle_passe}."
                )
                lien_url = ''
                try:
                    lien_url = url_for('flux.flux_modifier', id_transaction=d.get('id_transaction'))
                except Exception:
                    lien_url = ''
            id_action = journaliser_action_auto(
                'rapprochement_auto',
                'depense' if passe == 'depenses' else 'flux',
                entite_id=d.get('id_transaction') or '',
                description=description,
                id_societe=id_societe or None,
                resultat=d.get('statut') or '',
                lien_url=lien_url,
                detail=f"passe={passe}; score={d.get('score')}; id_ligne={d.get('id_ligne')}",
            )
            if id_action:
                nb_journalisees += 1
        except Exception:



            logging.warning(
                "Journalisation R05 rapprochement auto : échec sur une ligne (%s)",
                d.get('id_ligne'), exc_info=True,
            )
    return nb_journalisees





def _declencher_automatisation_quittances(resultat_rappro, id_societe):
    """Documentation retirée de la version publique."""
    from db.automatisation import mode_automatisation
    from helpers import envoyer_quittance_email

    details = (resultat_rappro or {}).get('details') or []
    ids_flux = {
        d['id_transaction'] for d in details
        if d.get('passe') != 'depenses' and d.get('id_transaction')
    }
    if not ids_flux:
        return {'tentes': 0, 'envoyes': 0}

    if mode_automatisation('quittance_email', id_societe=id_societe) != 'automatique':
        return {'tentes': 0, 'envoyes': 0}

    nb_envoyes = 0
    for id_transaction in ids_flux:
        try:
            resultat = envoyer_quittance_email(id_transaction, force=False)
        except Exception as e:



            logging.error(
                "Automatisation quittance : erreur inattendue sur %s : %s",
                id_transaction, e, exc_info=True,
            )
            continue
        if resultat and resultat.get('ok'):
            nb_envoyes += 1




    return {'tentes': len(ids_flux), 'envoyes': nb_envoyes}


@bp.route('/rapprochement')
def rapprochement():
    page       = safe_int(request.args.get('page'), 1)
    recherche  = request.args.get('q', '').strip()
    statut     = request.args.get('statut', None)
    id_societe = request.args.get('id_societe', None)
    id_ligne_cible=(request.args.get('id_ligne') or '').strip()
    ligne_cible=None
    if id_ligne_cible:
        ligne_cible=fetchone("SELECT id_ligne,id_societe,date_operation FROM releve_bancaire WHERE id_ligne=?",(id_ligne_cible,))
        if not ligne_cible:
            abort(404, description="Mouvement bancaire introuvable.")
        if id_societe and id_societe != ligne_cible.get('id_societe'):
            abort(400, description="Ce mouvement n'appartient pas à la société demandée.")
        id_societe=ligne_cible.get('id_societe')
        if statut or recherche:
            flash("Consultation du mouvement demandé : la recherche et le statut ont été retirés pour le rendre visible.",'info')
        statut,recherche=None,''
    _vc05_cibles(id_societe)
    releves_all = get_releve_bancaire(statut, id_societe)
    if id_ligne_cible:
        releves_all=[r for r in releves_all if r['id_ligne']==id_ligne_cible]
    stats       = get_stats_rapprochement(id_societe)
    societes    = get_societes()
    if recherche:
        r = recherche.lower()
        releves_all = [rv for rv in releves_all
                       if r in (rv.get('libelle') or '').lower()
                       or r in str(rv.get('montant') or '').lower()
                       or r in (rv.get('date_operation') or '').lower()]
    releves, pg = paginer(releves_all, page, par_page=25)

    flux_non_rapproches = get_flux_non_rapproches()
    if id_societe:
        flux_non_rapproches = [
            f for f in flux_non_rapproches
            if (f.get('id_societe') or '') == id_societe
        ]

    lignes_liees = {rv['id_ligne'] for rv in releves if liens_ligne_releve(rv['id_ligne'])}
    a_verifier = points_a_verifier_banque(id_societe)
    return render_template('rapprochement.html',
                           lignes_liees=lignes_liees, a_verifier=a_verifier,
                           **_vc05_contexte('Mouvement bancaire — '+id_ligne_cible if id_ligne_cible else ('Relevés bancaires' if id_societe else 'Relevés bancaires — toutes sociétés'),ligne_cible['date_operation'] if ligne_cible else 'Toutes les périodes',id_societe,fixer=bool(id_societe)),
                           vc05_ligne_cible=id_ligne_cible,
                           vc05_retour_liste=url_for('rapprochement.rapprochement',id_societe=id_societe or '',id_ligne=id_ligne_cible,q=recherche,statut=statut or '',page=pg['page']),
                           nombre_resultats=len(releves_all), filtre_statut=statut or '', releves=releves, pg=pg, stats=stats,
                           societes=societes, filtre_societe=id_societe or '',
                           flux_non_rapproches=flux_non_rapproches,
                           recherche=recherche, placeholder="Rechercher dans le relevé…")



@bp.route('/rapprochement/upload', methods=['POST'])
def rapprochement_upload():
    """Documentation retirée de la version publique."""
    fichier    = request.files.get('fichier')
    id_societe = request.form.get('id_societe', '').strip()

    if not fichier or not fichier.filename:
        if est_carte_interne():
            return _vc05_refus('Aucun fichier fourni.')
        flash('Aucun fichier fourni.', 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))
    if not id_societe:
        if est_carte_interne():
            return _vc05_refus('Veuillez sélectionner la société associée à ce relevé bancaire.')
        flash('Veuillez sélectionner la société associée à ce relevé bancaire.', 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    if est_carte_interne() and not fetchone('SELECT id_societe FROM societes WHERE id_societe=?',(id_societe,)):
        return _vc05_refus("Société introuvable pour cet import.")

    import csv, io, uuid, hashlib
    from datetime import datetime as _dt






    _SEUIL_DEFAUT_MS1 = date_plancher()
    _RE_DATE_ISO_MS1 = re.compile(r'^\d{4}-\d{2}-\d{2}$')
    importer_tout_historique = request.form.get('importer_tout_historique') in ('1', 'on', 'true')
    date_seuil_form = request.form.get('date_seuil', '').strip()
    if importer_tout_historique:
        seuil_actif_ms1 = False
        seuil_effectif_ms1 = None
    else:
        seuil_actif_ms1 = True
        seuil_effectif_ms1 = (
            date_seuil_form if _RE_DATE_ISO_MS1.match(date_seuil_form) else _SEUIL_DEFAUT_MS1
        )
    nb_anterieures = 0

    def _date_fr_ms1(iso):
        try:
            return _dt.strptime(iso, '%Y-%m-%d').strftime('%d/%m/%Y')
        except (ValueError, TypeError):
            return iso or ''

    def _normaliser_date(val):
        """Documentation retirée de la version publique."""
        val = val.strip().replace('\u202f', '').replace(' ', '')
        for fmt in ('%d/%m/%Y', '%d-%m-%Y', '%d/%m/%y', '%Y-%m-%d', '%d.%m.%Y'):
            try:
                return _dt.strptime(val, fmt).strftime('%Y-%m-%d')
            except ValueError:
                continue
        return val

    def _normaliser_montant(val):
        """Documentation retirée de la version publique."""
        return val.strip().replace('\u202f', '').replace('\xa0', '').replace(' ', '').replace(',', '.')

    def _detecter_separateur(sample):
        """Documentation retirée de la version publique."""
        counts = {';': sample.count(';'), ',': sample.count(','), '\t': sample.count('\t')}
        return max(counts, key=counts.get)

    def _socle_unique(conn, societe_id, date_op):
        """Documentation retirée de la version publique."""
        comptes = conn.execute(
            """
            SELECT id_compte
            FROM comptes_bancaires
            WHERE id_societe = ?
              AND COALESCE(actif, 1) = 1
              AND COALESCE(archive, 0) = 0
            ORDER BY id_compte
            """,
            (societe_id,),
        ).fetchall()
        exercices = conn.execute(
            """
            SELECT id_exercice
            FROM exercices_comptables
            WHERE id_societe = ?
              AND COALESCE(archive, 0) = 0
              AND date_debut <= ?
              AND date_fin >= ?
            ORDER BY date_debut, id_exercice
            """,
            (societe_id, date_op, date_op),
        ).fetchall()
        id_compte = comptes[0]["id_compte"] if len(comptes) == 1 else ""
        id_exercice = exercices[0]["id_exercice"] if len(exercices) == 1 else ""
        return id_compte, id_exercice


    raw_bytes = fichier.read()
    for enc in ('utf-8-sig', 'utf-8', 'latin-1', 'cp1252'):
        try:
            content = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:

        if est_carte_interne():
            return _vc05_refus("Impossible de lire ce fichier : encodage non reconnu. "
              "Exportez le relevé en UTF-8 depuis votre banque et réessayez.")
        flash("Impossible de lire ce fichier : encodage non reconnu. "
              "Exportez le relevé en UTF-8 depuis votre banque et réessayez.", 'danger')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))


    first_lines = content[:500]
    sep = _detecter_separateur(first_lines)

    reader = csv.DictReader(io.StringIO(content), delimiter=sep)




    import math as _math_au3
    _cles_date_au3 = ('Date', 'date', 'DATE', 'Date opération', 'Date de comptabilisation',
                      'Date valeur', 'Dateop')
    _cles_montant_au3 = ('Montant', 'montant', 'MONTANT', 'Montant en EUR')
    _cles_debit_au3 = ('Débit', 'Debit', 'DEBIT', 'Débit en EUR', 'Sortie')
    _cles_credit_au3 = ('Crédit', 'Credit', 'CREDIT', 'Crédit en EUR', 'Entrée')
    def _refus_illisible_au3(exc):
        logging.warning("Fichier CSV illisible pendant l'import releve bancaire : %s", exc)
        if est_carte_interne():
            return _vc05_refus("Fichier illisible : format CSV attendu. Aucune ligne n'a été importée.")
        flash("Fichier illisible : format CSV attendu.", 'danger')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    try:
        if reader.fieldnames:



            reader.fieldnames = [
                c.replace('\ufeff', '').replace('\u00ef\u00bb\u00bf', '').strip()
                for c in reader.fieldnames]
        colonnes_au3 = [c for c in (reader.fieldnames or []) if c is not None]
    except csv.Error as exc:
        return _refus_illisible_au3(exc)
    if not (any(c in colonnes_au3 for c in _cles_date_au3)
            and any(c in colonnes_au3 for c in
                    _cles_montant_au3 + _cles_debit_au3 + _cles_credit_au3)):


        try:
            for _ligne_au3 in csv.reader(io.StringIO(content), delimiter=sep):
                pass
        except csv.Error as exc:
            return _refus_illisible_au3(exc)
        msg_format_au3 = ("Format de relevé non reconnu : colonnes trouvées : "
                          + (', '.join(colonnes_au3[:12]) or '(aucune)')
                          + (' …' if len(colonnes_au3) > 12 else '')
                          + " ; attendu : Date + Montant, ou Date + Débit/Crédit.")
        if est_carte_interne():
            return _vc05_refus(msg_format_au3)
        flash(msg_format_au3, 'danger')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    cle_sens_au3 = next((c for c in colonnes_au3 if c.strip().lower() == 'sens'), None)

    if not current_app.config.get('TESTING'):
        try:
            backup_db()
        except Exception as exc:
            logging.warning("Sauvegarde avant import CSV bancaire impossible: %s", exc)
    n = 0
    erreurs = []
    ignores = 0
    rejets = []
    doublons = 0





    import uuid as _uuid_import
    id_import = f"IMP-{_uuid_import.uuid4().hex[:10].upper()}"












    rapprochement_auto_echec = 0
    from database import get_db_context
    try:
        with get_db_context(commit=True) as conn:
            for i, row in enumerate(reader):
                try:

                    date_brut = (row.get('Date') or row.get('date') or row.get('DATE') or
                                 row.get('Date opération') or row.get('Date de comptabilisation') or
                                 row.get('Date valeur') or row.get('Dateop') or '').strip()
                    if not date_brut:
                        ignores += 1
                        rejets.append(f"Ligne {i+2}: date absente — à vérifier.")
                        continue
                    date_op = _normaliser_date(date_brut)





                    if (seuil_actif_ms1 and _RE_DATE_ISO_MS1.match(date_op)
                            and date_op < seuil_effectif_ms1):
                        nb_anterieures += 1
                        continue


                    libelle = (row.get('Libellé') or row.get('Libelle') or row.get('libelle') or
                               row.get('LIBELLE') or row.get('Description') or row.get('Motif') or
                               row.get('Libellé simplifié') or row.get('Opération') or '').strip()


                    montant_euros = None






                    cas2_exclusif = any(c in row for c in _cles_debit_au3 + _cles_credit_au3)
                    montant_illisible = False
                    if not cas2_exclusif:
                        for cle in _cles_montant_au3:
                            val = (row.get(cle) or '').strip()
                            if val:
                                try:
                                    montant_euros = float(_normaliser_montant(val))
                                    if not _math_au3.isfinite(montant_euros):
                                        raise ValueError(val)
                                except ValueError:
                                    montant_euros = None
                                    montant_illisible = True
                                break

                        if (montant_euros is not None and not montant_illisible
                                and cle_sens_au3 is not None):
                            sens_brut = (row.get(cle_sens_au3) or '').strip().upper()
                            if sens_brut in ('D', 'DEBIT', 'DÉBIT'):
                                if val.startswith('+'):
                                    ignores += 1
                                    rejets.append(f"Ligne {i+2} : signe et sens contradictoires — à vérifier.")
                                    continue
                                montant_euros = -abs(montant_euros)
                            elif sens_brut in ('C', 'CREDIT', 'CRÉDIT'):
                                if val.startswith('-'):
                                    ignores += 1
                                    rejets.append(f"Ligne {i+2} : signe et sens contradictoires — à vérifier.")
                                    continue
                                montant_euros = abs(montant_euros)
                            else:
                                ignores += 1
                                rejets.append(f"Ligne {i+2} : sens illisible — à vérifier.")
                                continue
                    if montant_illisible:
                        ignores += 1
                        rejets.append(f"Ligne {i+2} : montant illisible — à vérifier.")
                        continue


                    if montant_euros is None:
                        debit_str  = (row.get('Débit') or row.get('Debit') or row.get('DEBIT') or
                                      row.get('Débit en EUR') or row.get('Sortie') or '').strip()
                        credit_str = (row.get('Crédit') or row.get('Credit') or row.get('CREDIT') or
                                      row.get('Crédit en EUR') or row.get('Entrée') or '').strip()
                        try:
                            debit  = float(_normaliser_montant(debit_str))  if debit_str  else 0.0
                            credit = float(_normaliser_montant(credit_str)) if credit_str else 0.0
                        except ValueError:
                            ignores += 1
                            rejets.append(f"Ligne {i+2}: montant absent ou invalide — à vérifier.")
                            continue
                        if not (_math_au3.isfinite(debit) and _math_au3.isfinite(credit)):
                            ignores += 1
                            rejets.append(f"Ligne {i+2} : montant illisible — à vérifier.")
                            continue
                        if debit or credit:
                            montant_euros = abs(credit) - abs(debit)
                        elif cas2_exclusif and not debit_str and not credit_str:
                            ignores += 1
                            rejets.append(f"Ligne {i+2} : colonnes Débit/Crédit vides — "
                                          "seule cette paire est lue quand elle existe.")
                            continue

                    if montant_euros is None:
                        ignores += 1
                        rejets.append(f"Ligne {i+2}: montant absent ou invalide — à vérifier.")
                        continue
                    montant = euros_to_cents(montant_euros)


                    ref = (row.get('Référence') or row.get('Reference') or row.get('Réf.') or
                           row.get('NumOp') or row.get('N° opération') or row.get('ID') or '').strip()
                    ref_source = ref
                    if not ref:
                        ref = f"IMP-{uuid.uuid4().hex[:8].upper()}"


                    sens = 'C' if montant >= 0 else 'D'
                    legacy_hash_ligne = hashlib.md5(
                        f"{date_op}|{libelle}|{montant}|{sens}".encode('utf-8')
                    ).hexdigest()
                    hash_ligne = hashlib.sha256(
                        f"CSV|{id_societe}|{date_op}|{libelle}|{montant}|{sens}|{ref_source}".encode('utf-8')
                    ).hexdigest()

                    if ref_source:
                        existe = conn.execute(
                            """
                            SELECT 1
                            FROM releve_bancaire
                            WHERE id_societe = ?
                              AND (hash_ligne = ? OR COALESCE(reference_banque, '') = ?)
                            """,
                            (id_societe, hash_ligne, ref_source),
                        ).fetchone()
                    else:
                        existe = conn.execute(
                            """
                            SELECT 1
                            FROM releve_bancaire
                            WHERE id_societe = ?
                              AND (
                                hash_ligne IN (?, ?)
                                OR (date_operation = ? AND montant = ? AND COALESCE(libelle, '') = ?)
                              )
                            """,
                            (id_societe, hash_ligne, legacy_hash_ligne, date_op, montant, libelle),
                        ).fetchone()
                    if existe:
                        doublons += 1
                        continue


                    id_ligne = f"BK-{uuid.uuid4().hex[:10].upper()}"
                    id_compte, id_exercice = _socle_unique(conn, id_societe, date_op)
                    conn.execute("""INSERT OR IGNORE INTO releve_bancaire
                                    (id_ligne, date_operation, libelle, montant,
                                     reference_banque, statut, id_societe, hash_ligne, id_import, sens)
                                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                                 (id_ligne, date_op, libelle, montant, ref,
                                  'Non rapproché', id_societe, hash_ligne, id_import,
                                  'debit' if montant < 0 else 'credit'))
                    if id_compte or id_exercice:
                        conn.execute(
                            "UPDATE releve_bancaire SET id_compte=?, id_exercice=? WHERE id_ligne=?",
                            (id_compte, id_exercice, id_ligne),
                        )
                    n += 1
                except sqlite3.IntegrityError as e:
                    logging.warning(f"Contrainte violée import releve ligne {i+2} : {e}")
                    erreurs.append(f"Ligne {i+2} : doublon ou contrainte de données")
                except sqlite3.OperationalError as e:
                    logging.error(f"Erreur base de données import releve ligne {i+2} : {e}")
                    erreurs.append(f"Ligne {i+2} : erreur technique base de données")
                except Exception as e:
                    logging.critical(f"Erreur inattendue import releve ligne {i+2} : {e}", exc_info=True)
                    erreurs.append(f"Ligne {i+2} : erreur inattendue")







            try:
                resultat_rappro = tenter_rapprochement_auto(conn, id_societe=id_societe)
            except sqlite3.OperationalError as exc:
                logging.warning(
                    "Rapprochement automatique post-import interrompu (verrou base) : %s", exc
                )
                resultat_rappro = None
                rapprochement_auto_echec = n
    except csv.Error as exc:



        logging.warning("Fichier CSV illisible pendant l'import releve bancaire : %s", exc)
        if est_carte_interne():
            return _vc05_refus("Fichier illisible : format CSV attendu. Aucune ligne n'a été importée.")
        flash("Fichier illisible : format CSV attendu.", 'danger')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    except Exception as exc:
        logging.error("Import bancaire à vérifier : %s",exc,exc_info=True)
        return _vc05_incertain(url_for('rapprochement.rapprochement',id_societe=id_societe))

    try:



        seuil_affiche_ms1 = _date_fr_ms1(seuil_effectif_ms1) if seuil_effectif_ms1 else ''
        if nb_anterieures:
            rejets.append(
                f"{nb_anterieures} ligne(s) antérieure(s) au {seuil_affiche_ms1} ignorée(s)."
            )





        enregistrer_rapport_import(
            id_societe, n, doublons, rejets, erreurs, resultat_rappro, id_import=id_import
        )




        _journaliser_rapprochements_auto(resultat_rappro, id_societe)







        auto_quittances = _declencher_automatisation_quittances(resultat_rappro, id_societe)



        msg = f'{n} ligne(s) importée(s) pour {id_societe}.'
        if doublons:
            msg += f' {doublons} ligne(s) ignorée(s) (doublons détectés par hash).'
        if nb_anterieures:
            msg += f' {nb_anterieures} ligne(s) antérieure(s) au {seuil_affiche_ms1} ignorée(s).'
        total_rappro = (resultat_rappro or {}).get('total', 0)
        if total_rappro:
            msg += f' {total_rappro} ligne(s) rapprochée(s) automatiquement.'
        if rapprochement_auto_echec:


            msg += (f' {rapprochement_auto_echec} rapprochement(s) automatique(s) '
                    'non tenté(s) (base momentanément occupée) — à vérifier manuellement.')
        if auto_quittances['envoyes']:
            msg += f" {auto_quittances['envoyes']} quittance(s) envoyée(s) automatiquement."
        if ignores or erreurs:
            msg += f' {ignores + len(erreurs)} ligne(s) à vérifier.'
        msg += ' Voir le récapitulatif complet.'
        flash(msg, 'success' if not erreurs and not rejets and not rapprochement_auto_echec else 'warning')
        return reponse_navigation('succes', destination=url_for('rapprochement.rapprochement_import_recap', id_import=id_import)) or redirect(url_for('rapprochement.rapprochement_import_recap', id_import=id_import))

    except Exception as exc:
        logging.error("Suite d'import bancaire à vérifier : %s",exc,exc_info=True)
        return _vc05_incertain(url_for('rapprochement.rapprochement',id_societe=id_societe))



@bp.route('/rapprochement/<id_ligne>/matcher', methods=['POST'])
def rapprochement_matcher(id_ligne):
    """Documentation retirée de la version publique."""
    from database import fetchone as _fetchone
    from db.loyers import rapprocher_ligne_bancaire_manuellement, RefusRapprochementManuel, _date_fr
    id_transaction = request.form.get('id_transaction','').strip()
    if not id_transaction:
        if est_carte_interne():
            return _vc05_refus('Sélectionnez un paiement.')
        flash('Sélectionnez un paiement.', 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    ligne_bancaire = _fetchone(
        """
        SELECT id_ligne, id_societe, id_import, date_operation, montant,
               COALESCE(id_transaction, '') AS id_transaction
        FROM releve_bancaire
        WHERE id_ligne = ?
        """,
        (id_ligne,),
    )
    if not ligne_bancaire:
        if est_carte_interne():
            return _vc05_refus("Ligne bancaire introuvable.")
        flash("Ligne bancaire introuvable.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    id_societe_ligne = (ligne_bancaire.get('id_societe') or '').strip()
    if not id_societe_ligne:
        if est_carte_interne():
            return _vc05_refus("Ligne bancaire sans entité — à vérifier.")
        flash("Ligne bancaire sans entité — à vérifier.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    flux = _fetchone(
        """
        SELECT f.id_transaction, f.mois_facturation, f.rapproche,
               b.id_societe
        FROM flux_financiers f
        LEFT JOIN locataires l ON l.id_locataire = f.id_locataire
        LEFT JOIN biens b ON b.id_bien = l.id_bien_affecte
        WHERE f.id_transaction = ?
        """,
        (id_transaction,),
    )
    if not flux:
        if est_carte_interne():
            return _vc05_refus("Paiement cible introuvable.")
        flash("Paiement cible introuvable.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    id_societe_flux = (flux.get('id_societe') or '').strip()
    if not id_societe_flux:
        if est_carte_interne():
            return _vc05_refus("Paiement sans entité résolue — à vérifier.")
        flash("Paiement sans entité résolue — à vérifier.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))
    if id_societe_flux != id_societe_ligne:
        if est_carte_interne():
            return _vc05_refus("Ligne bancaire et paiement de sociétés différentes — à décider.")
        flash("Ligne bancaire et paiement de sociétés différentes — à décider.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    mois_ligne = (ligne_bancaire.get('date_operation') or '')[:7]
    mois_flux = (flux.get('mois_facturation') or '')[:7]
    if not mois_ligne or not mois_flux or mois_ligne != mois_flux:
        if est_carte_interne():
            return _vc05_refus("Période bancaire incohérente avec le flux cible — à vérifier.")
        flash("Période bancaire incohérente avec le flux cible — à vérifier.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))
    if int(flux.get('rapproche') or 0) == 1:
        if est_carte_interne():
            return _vc05_refus("Paiement déjà rapproché.")
        flash("Paiement déjà rapproché.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))
    if (ligne_bancaire.get('id_transaction') or '').strip():
        if est_carte_interne():
            return _vc05_refus("Ligne bancaire deja rapprochee.")
        flash("Ligne bancaire deja rapprochee.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    retour=_vc05_retour_banque(id_societe_ligne,ligne_bancaire.get('id_import') or '')
    try:
        resultat_manuel=rapprocher_ligne_bancaire_manuellement(id_ligne,id_transaction)

        flash('Ligne rapprochée et paiement enregistré.' if (resultat_manuel or {}).get('paiement_cree') else 'Ligne rapprochée.', 'success')

        remplace = (resultat_manuel or {}).get('detail_remplace')
        if remplace:
            flash(f"Le paiement « Marquer payé » de {int(remplace['montant_paye']) / 100:.2f} € du "
                  f"{_date_fr(remplace['date_paiement'])} est remplacé par la ligne de la banque "
                  "(date et montant de la banque).", 'info')
        if (resultat_manuel or {}).get('trop_percu_cents'):
            flash(f"Trop-perçu de {resultat_manuel['trop_percu_cents'] / 100:.2f} € par rapport au "
                  "montant appelé de ce loyer.", 'warning')
    except RefusRapprochementManuel as exc:
        if est_carte_interne():
            return _vc05_refus(message_pour_utilisateur(exc))
        flash(message_pour_utilisateur(exc),'warning')
        return reponse_navigation('refus') or redirect(retour)
    except Exception as exc:
        logging.error("Résultat rapprochement manuel à vérifier %s : %s",id_ligne,exc,exc_info=True)
        return _vc05_incertain(url_for('rapprochement.rapprochement',id_societe=id_societe_ligne,id_ligne=id_ligne))
    return reponse_navigation('succes', destination=retour) or redirect(retour)



def _geste_pour_defaire(lien):
    """Documentation retirée de la version publique."""
    genre = lien['genre']
    if genre == 'loyer' and lien.get('archive'):
        return ('du ' + lien['libelle'] + ' (loyer annulé)', url_for('parametres.archives_liste'),
                '', "restaurez ce loyer dans les Archives",
                ', puis annulez le rapprochement sur sa fiche')
    if genre == 'tva':
        return ('du ' + lien['libelle'], url_for('tva_controle.prelevements', societe=lien['id_societe']),
                '', 'ouvrez la liste des prélèvements de TVA', ' et annulez le rattachement de ce prélèvement')
    if genre == 'incoherent' and lien.get('depense'):
        designation = 'de la ' + lien['libelle'] + ' (le lien entre elles est incohérent)'
        if lien.get('ecart') != 'societe':

            return (designation, None, '', '', '')
        return (designation, url_for('depenses.depense_modifier', id_depense=lien['id']),
                '', 'ouvrez la fiche de cette dépense',
                " et remettez-y la société de cette ligne de relevé, puis annulez le rapprochement")
    if genre == 'paiement' and lien.get('archive'):


        return ('du ' + lien['libelle'] + ' (loyer annulé)', url_for('parametres.archives_liste') + '#tab-loyers',
                '', 'restaurez ce loyer dans les Archives',
                ', puis ouvrez ses paiements et cliquez sur « Supprimer » en face de ce paiement')
    if genre == 'paiement':
        return ('du ' + lien['libelle'], url_for('flux.flux_enregistrer_paiement', id_transaction=lien['id']),
                '', 'ouvrez les paiements de ce loyer', ' et cliquez sur « Supprimer » en face de ce paiement')
    if genre == 'loyer':
        return ('du ' + lien['libelle'], url_for('flux.flux_modifier', id_transaction=lien['id']),
                '', 'ouvrez la fiche de ce loyer', ' et cliquez sur « Annuler le rapprochement »')
    if genre == 'depense':
        return ('de la ' + lien['libelle'], url_for('depenses.depense_modifier', id_depense=lien['id']),
                '', 'ouvrez la fiche de cette dépense', ' et cliquez sur « Annuler le rapprochement »')
    if genre == 'rapprochement' and lien.get('type_origine') == 'regularisation':
        return ('de ' + lien['libelle'], url_for('locatif.regularisation_rapprochement', id_reg=lien['id']),
                '', "ouvrez l'écran de rapprochement de cette régularisation", ' et supprimez la ligne de rapprochement')
    if genre == 'rapprochement':
        return ("d'" + lien['libelle'],
                url_for('comptabilite.rapprochement_generique_vue', type_origine=lien['type_origine'], id_origine=lien['id']),
                '', 'ouvrez ce rapprochement', ' et supprimez-en la ligne')
    libelle = lien['libelle']
    designation = ("d'" if libelle[:1].lower() in "aeiouyéèêh" else 'de ') + libelle
    if genre == 'statut':


        return (designation, url_for('rapprochement.rapprochement', **({'id_societe': lien['id_societe']}
                                                                       if lien.get('id_societe') else {})),
                '', 'ouvrez la page du rapprochement', '')
    return (designation, None, '', '', '')


def _refus_suppression_ligne(liens, avec_liens, liberer=False):
    """Documentation retirée de la version publique."""
    gestes = [_geste_pour_defaire(lien) for lien in liens]
    designations = ' et '.join(g[0] for g in gestes)
    debut = 'Cette ligne de relevé est rapprochée ' + designations
    debut += '' if debut.endswith('.') else '.'
    if liberer:
        debut = 'Cette ligne de relevé ne peut pas être libérée : elle est rapprochée ' + designations
        debut += '' if debut.endswith('.') else '.'
    if all(lien['genre'] == 'statut' for lien in liens):

        avant = ("Cette ligne de relevé est marquée « rapprochée », mais aucun loyer, aucune dépense ni aucune régularisation "
                 "ne la désigne. Rien n'a été supprimé. Ouvrez ")
        ancre = 'la page du rapprochement'
        apres = (", puis cliquez sur « Libérer la ligne », dans le bloc « À vérifier » en haut de la page. "
                 "La ligne reviendra « à rapprocher » ; vous pourrez alors la rapprocher ou la supprimer.")
        url = _geste_pour_defaire(liens[0])[1]
        if avec_liens and url:
            return Markup('{avant}<a href="{url}" class="alert-link">{ancre}</a>{apres}').format(
                avant=avant, url=url, ancre=ancre, apres=apres)
        texte = avant + ancre + apres
        return Markup(escape(texte)) if avec_liens else texte
    defaire = [g for g in gestes if g[1]]
    rien = "Rien n'a été modifié." if liberer else "Rien n'a été supprimé."
    suite = '' if liberer else ' Puis supprimez la ligne.'
    if not defaire:
        texte = debut + (" Rien n'a été modifié : gardez la ligne telle quelle."
                         if liberer else
                         " Rien n'a été supprimé : gardez la ligne telle quelle.")
        return Markup(escape(texte)) if avec_liens else texte

    if all(lien['genre'] == 'paiement' for lien in liens):
        ordre = "Retirez d'abord ce paiement"
    elif any(lien['genre'] == 'incoherent' and lien.get('depense') for lien in liens):
        ordre = "Contrôlez d'abord ce lien"
    elif all(lien['genre'] == 'tva' for lien in liens):
        ordre = "Défaites d'abord ce rattachement"
    else:
        ordre = "Annulez d'abord ce rapprochement"
    if not avec_liens:
        gestes_texte = ' ; '.join(f"{g[2]}{g[3]}{g[4]}" for g in defaire)
        return f"{debut} {ordre} : {gestes_texte}.{suite} {rien}"
    morceaux = Markup(' ; ').join(
        Markup('{debut}<a href="{url}" class="alert-link">{ancre}</a>{fin}').format(debut=g[2], url=g[1], ancre=g[3], fin=g[4])
        for g in defaire)
    return (Markup('{debut} {ordre} : {gestes}.{suite} {rien}')
            .format(debut=debut, ordre=ordre, gestes=morceaux, suite=suite, rien=rien))


def _liens_a_defaire(id_ligne, conn=None):
    """Documentation retirée de la version publique."""
    liens = liens_ligne_releve(id_ligne, conn)
    if not any(lien['genre'] in ('depense', 'statut') for lien in liens):
        return liens
    from routes.depenses import _lien_banque_coherent
    classes = []
    with (get_db_context() if conn is None else _SansFermeture(conn)) as lecture:
        ligne = lecture.execute("SELECT id_societe FROM releve_bancaire WHERE id_ligne = ?", (id_ligne,)).fetchone()
        societe_ligne = ligne['id_societe'] if ligne is not None else None
        for lien in liens:
            if lien['genre'] == 'statut':
                lien = dict(lien, id_societe=societe_ligne)
            elif lien['genre'] == 'depense':
                dep = lecture.execute("SELECT * FROM depenses WHERE id_depense = ?", (lien['id'],)).fetchone()
                if dep is not None and not _lien_banque_coherent(lecture, dep, lien['id'])[1]:



                    seule_societe = (bool(societe_ligne) and dep['id_societe'] != societe_ligne
                                     and not dict(dep).get('id_facture_repartie')
                                     and _lien_banque_coherent(lecture, dict(dep, id_societe=societe_ligne), lien['id'])[1])
                    lien = dict(lien, genre='incoherent', depense=True, ecart='societe' if seule_societe else 'autre')
            classes.append(lien)
    return classes


class _SansFermeture:
    """Documentation retirée de la version publique."""
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        return False


def _refus_ligne_en_texte(liens, liberer=False):
    """Documentation retirée de la version publique."""
    texte = _refus_suppression_ligne(liens, avec_liens=False, liberer=liberer)
    gestes = [g for g in (_geste_pour_defaire(lien) for lien in liens) if g[1]]
    if not gestes:
        return _vc05_refus(texte)
    action = url_for(request.endpoint, **(request.view_args or {}))
    liens_html = Markup(' ').join(
        Markup('<a href="{url}" class="alert-link">{libelle}</a>').format(url=g[1], libelle=g[3][:1].upper() + g[3][1:])
        for g in gestes)
    if est_navigation_unifiee():
        bloc = Markup('<form method="post" action="{action}" data-nav-formulaire="{formulaire}">'
                      '<div class="alert alert-warning mt-3" data-carte-confirmation>{liens}</div></form>').format(
            action=request.path, liens=liens_html,
            formulaire=request.form.get('nav_formulaire') or request.headers.get('X-Nav-Formulaire', ''))
        return reponse_navigation('refus', messages=[texte], formulaire_html=str(bloc))


    return str(Markup('<form method="post" action="{action}" data-carte-formulaire="vc05-{action}" data-carte-etat-saisie="refus">'
                      '<p class="alert alert-warning" role="alert">{texte}</p>'
                      '<div data-carte-confirmation>{liens}</div></form>').format(action=action, texte=texte, liens=liens_html))


MOTIF_LIBERATION = "aucun élément ne désigne cette ligne"


@bp.route('/rapprochement/<id_ligne>/liberer', methods=['POST'])
def rapprochement_liberer(id_ligne):
    """Documentation retirée de la version publique."""
    ligne=fetchone("SELECT id_societe,id_import FROM releve_bancaire WHERE id_ligne=?",(id_ligne,))
    if not ligne:
        if est_carte_interne():
            return _vc05_refus("Ligne bancaire introuvable.")
        flash("Ligne bancaire introuvable.",'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))
    retour=_vc05_retour_banque(ligne.get('id_societe') or '',ligne.get('id_import') or '')
    refus, statut_avant, annule = None, None, False
    try:
        with get_db_context(commit=True) as conn:
            try:
                conn.execute('BEGIN IMMEDIATE')
                courante=conn.execute("SELECT statut FROM releve_bancaire WHERE id_ligne=?",(id_ligne,)).fetchone()
                liens=_liens_a_defaire(id_ligne,conn)
                if courante is None:
                    refus="Ligne bancaire introuvable."
                elif not liens:
                    refus="Cette ligne n'est pas marquée « rapprochée » : il n'y a rien à libérer. Rien n'a été modifié."
                elif any(lien['genre']!='statut' for lien in liens):
                    refus=liens
                else:
                    statut_avant=courante['statut']
                    conn.execute("UPDATE releve_bancaire SET statut='Non rapproché', score_confiance=NULL WHERE id_ligne=?",(id_ligne,))



                    conn.execute("INSERT INTO journal_audit (type_action, entite_type, entite_id, description, detail_avant, "
                                 "detail_apres, ip_source, est_automatique, id_societe) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
                                 ('liberer_ligne','releve_bancaire',str(id_ligne),
                                  f"Ligne bancaire libérée par le bailleur : elle revient « à rapprocher ». Motif : {MOTIF_LIBERATION}.",
                                  f"statut={statut_avant}","statut=Non rapproché",request.remote_addr or '',
                                  ligne.get('id_societe') or None))
            except Exception:


                conn.rollback()
                annule=True
                raise
    except Exception as exc:
        logging.error("Libération de ligne à vérifier %s : %s",id_ligne,exc,exc_info=True)
        if not annule:


            return _vc05_incertain(retour)
        message="La ligne n'a pas été libérée : l'enregistrement a échoué et rien n'a été modifié. Vous pouvez réessayer."
        if est_carte_interne() or est_navigation_unifiee():
            return _vc05_refus(message)
        flash(message,'warning')
        return reponse_navigation('refus') or redirect(retour)
    if refus is not None:
        pur=est_carte_interne() or est_navigation_unifiee()
        if pur and isinstance(refus,list):
            return _refus_ligne_en_texte(refus,liberer=True)
        message=(_refus_suppression_ligne(refus,avec_liens=not pur,liberer=True) if isinstance(refus,list) else refus)
        if pur:
            return _vc05_refus(message)
        flash(message,'warning')
        return reponse_navigation('refus') or redirect(retour)
    flash("Ligne libérée : elle revient « à rapprocher ».",'success')
    return reponse_navigation('succes', destination=retour) or redirect(retour)


@bp.route('/rapprochement/<id_ligne>/supprimer', methods=['POST'])
def rapprochement_supprimer(id_ligne):


    ligne=fetchone("SELECT id_societe,id_import FROM releve_bancaire WHERE id_ligne=?",(id_ligne,))
    if not ligne:
        if est_carte_interne():
            return _vc05_refus("Ligne bancaire introuvable.")
        flash("Ligne bancaire introuvable.",'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))
    retour=_vc05_retour_banque(ligne.get('id_societe') or '',ligne.get('id_import') or '')


    liens=_liens_a_defaire(id_ligne)
    if liens:
        if est_carte_interne() or est_navigation_unifiee():
            return _refus_ligne_en_texte(liens)
        flash(_refus_suppression_ligne(liens,avec_liens=True),'warning')
        return redirect(retour)
    try:
        execute("DELETE FROM releve_bancaire WHERE id_ligne=?",(id_ligne,))
        enregistrer_action('SUPPRIMER','releve_bancaire',id_ligne,"Ligne bancaire supprimée")
        flash('Ligne bancaire supprimée.','success')
    except Exception as exc:
        logging.error("Suppression bancaire à vérifier %s : %s",id_ligne,exc,exc_info=True)
        return _vc05_incertain(retour)
    return reponse_navigation('succes', destination=retour) or redirect(retour)

@bp.route('/rapprochement/<id_ligne>/suggestions')
def rapprochement_suggestions(id_ligne):
    """Documentation retirée de la version publique."""
    try:
        suggestions = get_suggestions_rapprochement(id_ligne)
        return jsonify(suggestions)
    except Exception as e:
        logging.error(f"Erreur suggestions rapprochement ligne {id_ligne} : {e}", exc_info=True)
        return jsonify([]), 500




@bp.route('/rapprochement/import/<id_import>')
def rapprochement_import_recap(id_import):
    """Documentation retirée de la version publique."""
    rapport = get_rapport_import(id_import)
    if not rapport:
        if est_carte_interne():
            abort(404, description="Rapport d'import introuvable.")
        flash("Compte-rendu d'import introuvable.", 'warning')
        return reponse_navigation('refus') or redirect(_vc05_retour_banque(request.form.get('id_societe', '')))

    societes = get_societes()
    rappro = rapport.get('rapprochement') or {}
    details = rappro.get('details') or []




    details_par_passe = {}
    for d in details:
        details_par_passe.setdefault(d.get('passe'), []).append(d)




    lignes_non_rapprochees = fetchall(
        """
        SELECT id_ligne, date_operation, libelle, montant
        FROM releve_bancaire
        WHERE id_import = ? AND statut = 'Non rapproché'
        ORDER BY date_operation DESC
        """,
        (id_import,),
    )





    suggestions_a_valider = []
    sans_correspondance = []
    for ligne_nr in lignes_non_rapprochees:
        candidats = get_suggestions_rapprochement(ligne_nr['id_ligne'])
        if candidats:
            suggestions_a_valider.append({
                'ligne': ligne_nr,
                'meilleure_suggestion': candidats[0],
            })
        else:
            sans_correspondance.append(ligne_nr)

    return render_template(
        'rapprochement_recapitulatif.html',
        vc05_retour_liste=url_for('rapprochement.rapprochement_import_recap',id_import=id_import),
        **_vc05_contexte('Import bancaire — '+id_import,id_societe=rapport.get('id_societe'),retour=url_for('rapprochement.rapprochement',id_societe=rapport.get('id_societe') or '')),
        rapport=rapport,
        societes=societes,
        details_par_passe=details_par_passe,
        suggestions_a_valider=suggestions_a_valider,
        sans_correspondance=sans_correspondance,
    )




@bp.route('/rapprochement/<id_ligne>/annuler', methods=['POST'])
def rapprochement_annuler_approx(id_ligne):
    """Documentation retirée de la version publique."""
    ligne=fetchone("SELECT id_societe,id_import FROM releve_bancaire WHERE id_ligne=?",(id_ligne,)) or {}
    retour=_vc05_retour_banque(ligne.get('id_societe') or '',ligne.get('id_import') or '')
    try:
        resultat=annuler_rapprochement_approx(id_ligne,request.form)
    except QuestionExerciceDeclare as question:
        with get_db_context() as conn:
            return rendre_question_exercice_declare(conn,question.decision,retour,'annuler ce rapprochement')
    except AnnulationEchouee:

        resultat={'ok':False,'message':"Le rapprochement n'a pas été annulé : l'enregistrement a échoué et rien n'a été modifié. Vous pouvez réessayer."}
    except Exception as exc:
        logging.error("Annulation rapprochement à vérifier %s : %s",id_ligne,exc,exc_info=True)
        return _vc05_incertain(retour)
    if not resultat['ok'] and est_carte_interne():
        return _vc05_refus(resultat['message'])
    flash(resultat['message'],'success' if resultat['ok'] else 'warning')
    textes_apres_geste(resultat.get('textes_declarations'))
    return reponse_navigation('succes' if resultat['ok'] else 'refus', destination=retour) or redirect(retour)



