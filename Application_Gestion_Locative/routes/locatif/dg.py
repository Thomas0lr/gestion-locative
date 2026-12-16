"""Documentation retirée de la version publique."""
import logging
import sqlite3
from datetime import date, datetime
from helpers_flash import flash_db_error

from flask import render_template, request, redirect, url_for, flash, abort
from routes.locatif._vues_contextuelles import render_operations, perimetre_dossiers, flash_resultat_a_verifier

from database import (
    get_locataire_pour_avis,
    get_restitutions_dg, get_locataires_dg,
    fetchone, fetchall, execute, enregistrer_action,
    get_retenues_dg_auto,
    synchroniser_checklist_dg_restitue, get_timeline_sortie,
)
from helpers import generer_pdf_depuis_template, log_action, euros_to_cents, cents_to_euros, log_exception_visible
from helpers import euros_to_cents_ou_none
from db.core import get_db_context
from db.operations import enregistrer_restitution_unique, get_date_sortie_effective
from . import bp

from db.depot_garantie import (

    _calc_date_limite_dg, _qualifier_solde_dg_a_echeance,
    calculer_majoration_dg, MajorationDGIncalculable,
    preparer_attestation_restitution,
)
from services.mention_decompte import loi_89_s_applique_au_locataire

def _calculer_penalite_lettre(id_locataire, rest, loc):
    """Documentation retirée de la version publique."""
    return calculer_majoration_dg(id_locataire, rest, loc.get('depot_garantie'),
                                  aujourdhui=date.today())

def _contexte_majoration_lettre(res, rest):
    """Documentation retirée de la version publique."""
    if not res or (res.get('majoration') or 0) <= 0:
        return None

    def _fr(d):
        return d.strftime('%d/%m/%Y') if d else ''

    conforme = not bool(rest.get('presence_degradations'))
    cles_iso = (rest.get('date_remise_cles') or '')[:10]
    try:
        date_cles = _fr(date.fromisoformat(cles_iso))
    except ValueError:
        date_cles = cles_iso
    return {
        'majoration': res['majoration'],
        'nb_mois': res['nb_mois'],
        'assiette': res['assiette'],
        'net_restant_du': res['net_restant_du'],
        'total_a_restituer': res['total_a_restituer'],
        'delai_legal': 'un mois' if conforme else 'deux mois',
        'date_cles': date_cles,
        'date_fin': _fr(res.get('date_fin')),
        'restitue': rest.get('statut') == 'Restitué',
    }

def _refuser_lettre_majoration_incalculable(id_locataire, exc):
    """Documentation retirée de la version publique."""
    flash(str(exc), 'danger')
    return redirect(url_for('locatif.dg_restitution', id_locataire=id_locataire))

def _refus_lettre_sans_restitution(id_locataire, loc):
    """Documentation retirée de la version publique."""
    flash(
        f"Aucune restitution n'est enregistrée pour {loc.get('identite_complete') or id_locataire} : "
        "la lettre ne peut pas être générée. Remplissez le formulaire « Restitution du dépôt "
        "de garantie » et cliquez sur « Enregistrer la restitution », puis revenez générer "
        "la lettre.", 'danger')
    return redirect(url_for('locatif.dg_restitution', id_locataire=id_locataire))

def _confirmation_forfait_requise(id_locataire, deductions_cents):
    """Documentation retirée de la version publique."""
    try:
        retenues = get_retenues_dg_auto(id_locataire)
    except Exception as e:
        logging.warning(f"Erreur calcul retenues auto (confirmation forfait) {id_locataire} : {e}")
        return False
    if not retenues or retenues.get('source') != 'fallback':
        return False
    nb_nouv = int(retenues.get('nb_degradations_nouvelles') or 0)
    forfait = nb_nouv * 5000
    if forfait <= 0:
        return False

    return abs(int(deductions_cents) - forfait) <= 100

@bp.route('/dg')
def dg_liste():
    restitutions  = get_restitutions_dg()
    tous_dg       = get_locataires_dg()

    dernieres = fetchall('SELECT id_locataire, statut FROM restitutions_dg WHERE rowid IN (SELECT MAX(rowid) FROM restitutions_dg GROUP BY id_locataire)')
    restit_ids = {r['id_locataire'] for r in dernieres if r['statut'] == 'Restitué'}
    today_str     = date.today().isoformat()
    today         = date.today()
    locataires_dg = []

    for l in tous_dg:
        if (l['id_locataire'] not in restit_ids
                and l['statut_locataire'] == 'Sorti'
                and (not (get_date_sortie_effective(l['id_locataire']) or l['date_expiration_bail'])
                     or (get_date_sortie_effective(l['id_locataire']) or l['date_expiration_bail']) <= today_str)):

            rest = fetchone("""
                SELECT *
                FROM restitutions_dg
                WHERE id_locataire = ?
                ORDER BY rowid DESC LIMIT 1
            """, (l['id_locataire'],))

            date_remise = ''
            presence_deg = 0
            if rest:
                date_remise = rest.get('date_remise_cles') or ''
                presence_deg = rest.get('presence_degradations') or 0

            if not date_remise:
                date_remise = get_date_sortie_effective(l['id_locataire']) or l.get('date_expiration_bail') or ''

            date_lim = _calc_date_limite_dg(date_remise, presence_deg)
            jours_restants = (date_lim - today).days if date_lim else None

            rest_calcul = dict(rest) if rest else {'presence_degradations': 0}
            rest_calcul['date_remise_cles'] = date_remise
            penalite = 0
            nb_mois_retard = 0
            penalite_erreur = None
            try:
                res_maj = calculer_majoration_dg(
                    l['id_locataire'], rest_calcul, l.get('depot_garantie'), aujourdhui=today)
                qualification = res_maj['qualification']
                if jours_restants is not None and jours_restants < 0:
                    penalite = res_maj['majoration']
                    nb_mois_retard = res_maj['nb_mois']
            except MajorationDGIncalculable as exc:

                qualification = 'du'
                penalite = None
                nb_mois_retard = None
                penalite_erreur = str(exc)
            except Exception:
                logging.warning("Qualification du dépôt impossible pour %s",
                                l['id_locataire'], exc_info=True)
                qualification = 'a_verifier'

            l_enrichi = dict(l)
            l_enrichi['date_limite'] = date_lim.isoformat() if date_lim else None
            l_enrichi['jours_restants'] = jours_restants
            l_enrichi['penalite'] = penalite
            l_enrichi['nb_mois_retard'] = nb_mois_retard
            l_enrichi['penalite_erreur'] = penalite_erreur

            l_enrichi['penalite_a_verifier'] = qualification == 'a_verifier'
            l_enrichi['penalite_hors_loi_89'] = qualification == 'hors_loi_89'
            locataires_dg.append(l_enrichi)

    SEUIL_URGENCE_JOURS = 15

    def _tri_urgence(l):
        jr = l.get('jours_restants')
        if jr is None:
            return (2, 0)
        return (0 if jr < 0 else 1, jr)

    dg_urgents = sorted(
        [l for l in locataires_dg
         if l.get('jours_restants') is None
         or l.get('jours_restants') <= SEUIL_URGENCE_JOURS],
        key=_tri_urgence,
    )

    ids_dossiers, chemin_dossiers, filtres_dossiers = perimetre_dossiers()
    if ids_dossiers is not None:
        restitutions = [l for l in restitutions if l['id_locataire'] in ids_dossiers]
        locataires_dg = [l for l in locataires_dg if l['id_locataire'] in ids_dossiers]
        dg_urgents = [l for l in dg_urgents if l['id_locataire'] in ids_dossiers]
    return render_operations('dg_liste.html', chemin_dossiers=chemin_dossiers, filtres_dossiers=filtres_dossiers,
                           restitutions=restitutions,
                           locataires_dg=locataires_dg,
                           dg_urgents=dg_urgents,
                           seuil_urgence=SEUIL_URGENCE_JOURS)

MSG_RETENUE_ILLISIBLE = (
    "Le montant des retenues n'a pas pu être lu : « {saisie} ». Rien n'a été "
    "enregistré. Écrivez un montant en euros, par exemple 150 ou 150,25.")

MSG_DEPOT_ILLISIBLE = (
    "Le montant du dépôt de garantie n'a pas pu être lu : « {saisie} ». Rien "
    "n'a été enregistré. Écrivez un montant en euros, par exemple 150 ou 150,25.")

def controler_montants_dg_lisibles(form, champs):
    """Documentation retirée de la version publique."""
    messages = []
    for nom, modele in champs:
        brut = form.get(nom) or ''
        if brut.strip() and euros_to_cents_ou_none(brut) is None:
            messages.append(modele.format(saisie=brut))
    return messages

CHAMPS_DETAIL_RETENUES = ('retenue_loyers', 'retenue_degradations',
                          'retenue_nettoyage', 'retenue_autres')

def _detail_rempli(form):
    """Documentation retirée de la version publique."""
    return any((form.get(nom) or '').strip() for nom in CHAMPS_DETAIL_RETENUES)

def _centimes_detail(form):
    """Documentation retirée de la version publique."""
    detail = {}
    for nom in CHAMPS_DETAIL_RETENUES:
        brut = (form.get(nom) or '').strip()
        detail[nom] = (euros_to_cents_ou_none(brut) or 0) if brut else 0
    return detail

def _euros_txt(centimes):
    return "%.2f" % cents_to_euros(centimes)

def _preremplissage_dg(id_locataire, retenues_auto):
    """Documentation retirée de la version publique."""
    prerempli = {nom: '' for nom in CHAMPS_DETAIL_RETENUES}
    prerempli['deductions'] = _euros_txt(0)
    derniere = fetchone(
        "SELECT * FROM restitutions_dg WHERE id_locataire = ? ORDER BY rowid DESC LIMIT 1",
        (id_locataire,))
    if derniere:
        def _entier_lisible(valeur):
            try:
                return int(valeur or 0)
            except (TypeError, ValueError):
                return None

        details = {nom: _entier_lisible(derniere.get(nom)) for nom in CHAMPS_DETAIL_RETENUES}
        total_enregistre = _entier_lisible(derniere.get('deductions'))
        if total_enregistre is None or None in details.values():

            prerempli['deductions'] = (str(derniere.get('deductions')) if total_enregistre is None
                                       else _euros_txt(total_enregistre))
        else:

            ligne_mixte = total_enregistre > 0 and total_enregistre != sum(details.values())
            if any(details.values()) and not ligne_mixte:
                for nom, c in details.items():
                    prerempli[nom] = _euros_txt(c)
                prerempli['deductions'] = _euros_txt(sum(details.values()))
            else:
                prerempli['deductions'] = _euros_txt(total_enregistre)
        prerempli['statut'] = derniere.get('statut') or ''
        prerempli['date_remise_cles'] = (derniere.get('date_remise_cles') or '')[:10]
        prerempli['notes'] = derniere.get('notes') or ''
        prerempli['date_restitution'] = (derniere.get('date_restitution') or '')[:10]
        prerempli['presence_degradations'] = 1 if derniere.get('presence_degradations') else 0
    elif retenues_auto:

        prerempli['deductions'] = _euros_txt(retenues_auto.get('total_retenues') or 0)
    return prerempli

def controler_date_restitution(statut, date_restitution, date_remise_cles, aujourdhui=None):
    """Documentation retirée de la version publique."""
    if statut != 'Restitué':
        return None
    aujourdhui = aujourdhui or date.today()
    try:
        restitution = date.fromisoformat((date_restitution or '').strip())
    except ValueError:
        return "Indiquez la date de restitution effective."
    if restitution > aujourdhui:
        return ("La date de restitution ne peut pas être postérieure à aujourd'hui "
                "pour un dossier “Restitué” ; pour une restitution prévue, laissez "
                "le statut “En cours”.")
    try:
        cles = date.fromisoformat((date_remise_cles or '').strip())
    except ValueError:
        return None
    if restitution < cles:
        return (f"La date de restitution ({restitution.strftime('%d/%m/%Y')}) est "
                f"antérieure à la remise des clés ({cles.strftime('%d/%m/%Y')}) : "
                f"vérifiez les deux dates.")
    return None

MSG_RETENUE_LOYERS_SANS_DU = (
    "La retenue sur loyers ({retenue}) dépasse les loyers restant dus enregistrés ({dus}) : "
    "le solde de tout compte ne la reprend pas. Enregistrez le loyer dû, ou corrigez la retenue.")

def solde_tout_compte_pour_alerte(id_locataire):
    """Documentation retirée de la version publique."""
    try:
        loc = fetchone("SELECT date_expiration_bail FROM locataires WHERE id_locataire = ?", (id_locataire,))
        date_sortie = get_date_sortie_effective(id_locataire) or (loc or {}).get('date_expiration_bail')
        if not date_sortie:
            return None
        from db.operations import calculer_solde_tout_compte
        return calculer_solde_tout_compte(id_locataire, date_sortie)
    except Exception as e:
        logging.warning(f"Alerte retenue sur loyers : calcul impossible {id_locataire} : {e}")
        return None

def alerte_retenue_loyers(id_locataire, stc):
    """Documentation retirée de la version publique."""
    if not stc:
        return None
    derniere = fetchone(
        "SELECT retenue_loyers FROM restitutions_dg WHERE id_locataire = ? ORDER BY rowid DESC LIMIT 1",
        (id_locataire,))
    try:
        retenue = int((derniere or {}).get('retenue_loyers') or 0)
        dus = int(stc['bilan_flux']['total_du'])
    except (KeyError, TypeError, ValueError):
        return None
    if retenue <= 0 or retenue <= dus:
        return None
    from helpers import montant_fr
    return MSG_RETENUE_LOYERS_SANS_DU.format(retenue=montant_fr(retenue), dus=montant_fr(dus))

def _rendre_form_dg(loc, id_locataire, valeurs_soumises=None, confirmation=False, etat=None):
    """Documentation retirée de la version publique."""
    retenues_auto = None
    try:
        retenues_auto = get_retenues_dg_auto(id_locataire)
    except Exception as e:
        logging.warning(f"Erreur calcul retenues auto DG {id_locataire} : {e}")

    timeline = get_timeline_sortie(id_locataire, loc)

    import uuid
    return render_operations('dg_restitution_form.html', loc=loc,
                           jeton_restitution=request.form.get('jeton_restitution') or uuid.uuid4().hex,
                           carte_etat_saisie=etat or ('confirmation' if confirmation else ('refus' if valeurs_soumises is not None else 'propre')),
                           carte_verification_url=url_for('locatif.dg_restitution_apercu', id_locataire=id_locataire),
                           today_iso=date.today().isoformat(),
                           retenues_auto=retenues_auto,
                           prerempli=_preremplissage_dg(id_locataire, retenues_auto),
                           alerte_retenue_loyers=alerte_retenue_loyers(
                               id_locataire, solde_tout_compte_pour_alerte(id_locataire)),
                           timeline=timeline,
                           valeurs_soumises=valeurs_soumises)

@bp.route('/dg/<id_locataire>', methods=['GET','POST'])
def dg_restitution(id_locataire):
    loc = get_locataire_pour_avis(id_locataire)
    if not loc: abort(404)
    if request.method == 'POST':
        f = request.form

        montant_dg       = euros_to_cents(f.get('montant_dg') or 0)
        deductions       = euros_to_cents(f.get('deductions') or 0)
        montant_restitue = max(0, montant_dg - deductions)
        presence_deg = 1 if f.get('presence_degradations') else 0
        date_remise  = f.get('date_remise_cles', '').strip()
        statut       = f.get('statut', 'En cours')

        valeurs_soumises = {
            'montant_dg':            f.get('montant_dg', ''),
            'deductions':            f.get('deductions', ''),
            **{nom: f.get(nom, '') for nom in CHAMPS_DETAIL_RETENUES},
            'motif_deductions':      f.get('motif_deductions', ''),
            'statut':                statut,
            'notes':                 f.get('notes', ''),
            'date_remise_cles':      date_remise,
            'date_restitution':      f.get('date_restitution', date.today().isoformat()),
            'presence_degradations': presence_deg,
        }

        messages_illisibles = controler_montants_dg_lisibles(
            f, (('montant_dg', MSG_DEPOT_ILLISIBLE),
                ('deductions', MSG_RETENUE_ILLISIBLE))
            + tuple((nom, MSG_RETENUE_ILLISIBLE) for nom in CHAMPS_DETAIL_RETENUES))
        if messages_illisibles:
            for _msg in messages_illisibles:
                flash(_msg, 'danger')
            return _rendre_form_dg(loc, id_locataire, valeurs_soumises)

        detail_ecrit = None
        if _detail_rempli(f):
            detail_ecrit = _centimes_detail(f)
            deductions = sum(detail_ecrit.values())
            montant_restitue = max(0, montant_dg - deductions)
            valeurs_soumises['deductions'] = _euros_txt(deductions)

        if not date_remise:
            flash(
                "La date de remise des clés est obligatoire pour calculer le délai "
                "légal de restitution du dépôt de garantie (Art. 22 loi 89-462).",
                'danger'
            )
            return _rendre_form_dg(loc, id_locataire, valeurs_soumises)

        refus_date = controler_date_restitution(statut, f.get('date_restitution', ''), date_remise)
        if refus_date:
            flash(refus_date, 'danger')
            return _rendre_form_dg(loc, id_locataire, valeurs_soumises)

        if deductions > montant_dg:
            flash(
                f"Les déductions ({cents_to_euros(deductions):.2f} €) dépassent le "
                f"dépôt de garantie ({cents_to_euros(montant_dg):.2f} €) : le "
                f"décompte remis au locataire ne peut pas retenir plus que le "
                f"dépôt. Vérifiez les montants (le surplus éventuel relève d'une "
                f"créance distincte, pas de la restitution du dépôt).",
                'danger'
            )
            return _rendre_form_dg(loc, id_locataire, valeurs_soumises)

        if _confirmation_forfait_requise(id_locataire, deductions) \
                and f.get('confirmation_forfait_dg') != '1':
            flash(
                "La retenue pour dégradations repose sur le forfait de 50 €/dégradation "
                "(non basé sur un devis réel). Confirmez explicitement ce montant, ou "
                "ajustez-le selon un devis, avant d'enregistrer une restitution qui "
                "figurera sur le décompte envoyé au locataire.",
                'danger'
            )
            return _rendre_form_dg(loc, id_locataire, valeurs_soumises, confirmation=True)

        try:
            valeurs = dict(id_locataire=id_locataire,
                           date_restitution=f.get('date_restitution', date.today().isoformat()),
                           depot_initial=montant_dg, montant_restitue=montant_restitue,
                           montant_dg=montant_dg, deductions=deductions,
                           motif_deductions=f.get('motif_deductions',''), statut=statut,
                           notes=f.get('notes',''), date_remise_cles=date_remise,
                           presence_degradations=presence_deg)
            if detail_ecrit is not None:
                valeurs.update(detail_ecrit)
            with get_db_context(commit=True) as conn:
                conn.execute('BEGIN IMMEDIATE')
                id_rest, cree = enregistrer_restitution_unique(
                    conn, valeurs, f.get('jeton_restitution'), 'dg')

            if statut == 'Restitué':
                synchroniser_checklist_dg_restitue(id_locataire)
            if not cree:
                flash('Cette restitution a déjà été enregistrée.', 'info')
                return redirect(url_for('locatif.dg_liste'))
            log_action('Création', 'restitution_dg', id_locataire, f"Montant restitué : {cents_to_euros(montant_restitue):.2f} €")

            flash(f'Restitution enregistrée : {cents_to_euros(montant_restitue):.2f} € à restituer.', 'success')
            return redirect(url_for('locatif.dg_liste'))
        except ValueError as e:
            flash(str(e), 'danger')
            return _rendre_form_dg(loc, id_locataire, valeurs_soumises)
        except Exception as e:
            logging.error("Erreur restitution DG %s : %s", id_locataire, e, exc_info=True)
            flash_resultat_a_verifier()
        return _rendre_form_dg(loc, id_locataire, valeurs_soumises, etat='a_verifier')

    return _rendre_form_dg(loc, id_locataire)

@bp.route('/dg/<id_locataire>/apercu')
def dg_restitution_apercu(id_locataire):
    loc = get_locataire_pour_avis(id_locataire)
    if not loc: abort(404)

    rest = fetchone("""SELECT * FROM restitutions_dg WHERE id_locataire=?
                       ORDER BY rowid DESC LIMIT 1""",
                    (id_locataire,))
    today = date.today().strftime('%d/%m/%Y')

    blocage_penalite = request.args.get('blocage_penalite') == '1'
    return render_template('dg_restitution_apercu.html', loc=loc, rest=rest,
                           today=today, blocage_penalite=blocage_penalite,
                           attestation=preparer_attestation_restitution(rest, loc.get('depot_garantie')),
                           loi_89=loi_89_s_applique_au_locataire(loc))

@bp.route('/dg/<id_locataire>/pdf')
def dg_restitution_pdf(id_locataire):
    """Documentation retirée de la version publique."""
    from flask import current_app
    from pdf_service import calculer_code_verification, html_vers_pdf, generer_qr_authenticite, get_pdf_engine

    if not get_pdf_engine():
        flash("Aucun moteur PDF installé. Exécutez : pip install weasyprint  ou  pip install xhtml2pdf", 'danger')
        return redirect(url_for('locatif.dg_restitution_apercu', id_locataire=id_locataire))

    loc = get_locataire_pour_avis(id_locataire)
    if not loc: abort(404)
    rest = fetchone("""SELECT * FROM restitutions_dg WHERE id_locataire=?
                        ORDER BY rowid DESC LIMIT 1""",
                    (id_locataire,))

    attestation = preparer_attestation_restitution(rest, loc.get('depot_garantie'))
    if not attestation['certifiable']:

        raison = attestation['raison']
        apercu = attestation.get('apercu_consultable', True)
        if raison == "la restitution n'est pas encore effectuée":
            texte = "Le PDF de restitution n'est pas produit : " + raison + "."
        elif raison == "aucune restitution n'est enregistrée":

            texte = ("Le PDF de restitution n'est pas produit : " + raison
                     + ". Enregistrez la restitution du dépôt de garantie, puis revenez ici.")
        else:
            texte = ("Le PDF de restitution n'est pas produit : " + raison
                     + ". Corrigez la restitution du dépôt de garantie, puis revenez ici.")
        if apercu:
            texte += " L'aperçu « Projet » reste consultable."
        flash(texte, 'danger')
        return redirect(url_for('locatif.dg_restitution', id_locataire=id_locataire,
                                pdf_refuse=1 if apercu else 'sans_apercu'))
    today_str = date.today().strftime('%d/%m/%Y')

    donnees_qr = {
        'type': 'restitution_dg',
        'id_locataire': id_locataire,
        'locataire': loc['identite_complete'],

        'montant_restitue': round(float(rest['montant_restitue'] or 0) / 100, 2) if rest else 0,
        'date_restitution': (rest['date_restitution'] or '') if rest else '',
        'date_generation': datetime.now().isoformat(),
    }
    base_url = request.url_root.rstrip('/')
    qr_base64 = generer_qr_authenticite(donnees_qr, current_app.secret_key, base_url)
    code_verification = calculer_code_verification(donnees_qr, current_app.secret_key)

    nom = f"Restitution_DG_{loc['identite_complete']}_{date.today().strftime('%Y-%m-%d')}.pdf".replace(' ', '_')
    return generer_pdf_depuis_template('dg_restitution_apercu.html', {
        'loc': loc, 'rest': rest, 'attestation': attestation,
        'today': today_str, 'qr_base64': qr_base64,
        'loi_89': loi_89_s_applique_au_locataire(loc),
        'code_verification': code_verification,
        'mode_pdf': True,
    }, nom)

@bp.route('/dg/<id_locataire>/lettre')
def dg_lettre_restitution(id_locataire):
    """Documentation retirée de la version publique."""
    loc = get_locataire_pour_avis(id_locataire)
    if not loc:
        abort(404)

    rest = fetchone("""SELECT * FROM restitutions_dg WHERE id_locataire=?
                       ORDER BY rowid DESC LIMIT 1""",
                    (id_locataire,))
    if not rest:
        return _refus_lettre_sans_restitution(id_locataire, loc)

    societe = None
    if loc.get('id_societe'):
        societe = fetchone("SELECT * FROM societes WHERE id_societe = ?",
                           (loc['id_societe'],))

    edl_entree = fetchone("""
        SELECT date_edl FROM etats_lieux
        WHERE id_locataire = ? AND type_edl = 'Entree'
          AND (archive = 0 OR archive IS NULL)
        ORDER BY date_edl ASC LIMIT 1
    """, (id_locataire,))
    edl_sortie = fetchone("""
        SELECT date_edl FROM etats_lieux
        WHERE id_locataire = ? AND type_edl = 'Sortie'
          AND (archive = 0 OR archive IS NULL)
        ORDER BY date_edl DESC LIMIT 1
    """, (id_locataire,))

    penalite = 0
    nb_mois_retard = 0
    res_maj = None
    try:
        res_maj = _calculer_penalite_lettre(
            id_locataire, rest, loc)
        penalite, nb_mois_retard = res_maj["majoration"], res_maj["nb_mois"]
        repli_restitue_sans_date = res_maj["repli_restitue_sans_date"]
        if repli_restitue_sans_date:
            flash(
                "Dossier marqué « Restitué » sans date de restitution "
                "valide : la pénalité affichée court jusqu'à "
                "aujourd'hui — renseignez la date réelle.",
                'warning',
            )
    except MajorationDGIncalculable as exc:
        return _refuser_lettre_majoration_incalculable(id_locataire, exc)
    except Exception as exc:
        info = log_exception_visible(
            "routes/locatif/dg.py:dg_lettre_restitution — calcul pénalité DG",
            exc, bloquant=True,
        )
        if request.args.get('confirmer_sans_penalite') == '1':

            flash(
                "Le calcul de la pénalité de retard a échoué (référence "
                f"{info['identifiant']}) — vous avez confirmé l'envoi de la "
                "lettre SANS pénalité de retard. Vérifiez ce choix.",
                'warning',
            )
            penalite = 0
            nb_mois_retard = 0
            res_maj = None
        else:
            flash(
                "Impossible de générer la lettre de restitution : le calcul de "
                "la pénalité de retard légale a échoué (données de loyer ou de "
                f"date manquantes/corrompues, référence {info['identifiant']}). "
                "Vérifiez le loyer HC du bail et la date de remise des clés, "
                "puis réessayez. Si vous êtes certain qu'aucune pénalité n'est "
                "due, revenez ici et confirmez explicitement.",
                'danger',
            )
            return redirect(url_for('locatif.dg_restitution_apercu', id_locataire=id_locataire, blocage_penalite=1))

    today_str = date.today().strftime('%d/%m/%Y')
    return render_template('dg_lettre_restitution.html',
                           loc=loc, rest=rest, societe=societe,
                           edl_entree=edl_entree, edl_sortie=edl_sortie,
                           penalite=penalite,
                           nb_mois_retard=nb_mois_retard,
                           maj=_contexte_majoration_lettre(res_maj, rest),
                           loi_89=loi_89_s_applique_au_locataire(loc),
                           today=today_str)

@bp.route('/dg/<id_locataire>/lettre/pdf')
def dg_lettre_restitution_pdf(id_locataire):
    """Documentation retirée de la version publique."""
    from flask import current_app
    from pdf_service import calculer_code_verification, generer_qr_authenticite, get_pdf_engine

    if not get_pdf_engine():
        flash("Aucun moteur PDF installé.", 'danger')
        return redirect(url_for('locatif.dg_lettre_restitution', id_locataire=id_locataire))

    loc = get_locataire_pour_avis(id_locataire)
    if not loc:
        abort(404)

    rest = fetchone("""SELECT * FROM restitutions_dg WHERE id_locataire=?
                       ORDER BY rowid DESC LIMIT 1""",
                    (id_locataire,))
    if not rest:
        return _refus_lettre_sans_restitution(id_locataire, loc)

    societe = None
    if loc.get('id_societe'):
        societe = fetchone("SELECT * FROM societes WHERE id_societe = ?",
                           (loc['id_societe'],))

    edl_entree = fetchone("""
        SELECT date_edl FROM etats_lieux
        WHERE id_locataire = ? AND type_edl = 'Entree'
          AND (archive = 0 OR archive IS NULL)
        ORDER BY date_edl ASC LIMIT 1
    """, (id_locataire,))
    edl_sortie = fetchone("""
        SELECT date_edl FROM etats_lieux
        WHERE id_locataire = ? AND type_edl = 'Sortie'
          AND (archive = 0 OR archive IS NULL)
        ORDER BY date_edl DESC LIMIT 1
    """, (id_locataire,))

    penalite = 0
    nb_mois_retard = 0
    res_maj = None
    try:
        res_maj = _calculer_penalite_lettre(
            id_locataire, rest, loc)
        penalite, nb_mois_retard = res_maj["majoration"], res_maj["nb_mois"]
        repli_restitue_sans_date = res_maj["repli_restitue_sans_date"]
        if repli_restitue_sans_date:
            flash(
                "Dossier marqué « Restitué » sans date de restitution "
                "valide : la pénalité affichée court jusqu'à "
                "aujourd'hui — renseignez la date réelle.",
                'warning',
            )
    except MajorationDGIncalculable as exc:
        return _refuser_lettre_majoration_incalculable(id_locataire, exc)
    except Exception as exc:
        info = log_exception_visible(
            "routes/locatif/dg.py:dg_lettre_restitution_pdf — calcul pénalité DG",
            exc, bloquant=True,
        )
        if request.args.get('confirmer_sans_penalite') == '1':
            flash(
                "Le calcul de la pénalité de retard a échoué (référence "
                f"{info['identifiant']}) — vous avez confirmé le téléchargement "
                "du PDF SANS pénalité de retard. Vérifiez ce choix.",
                'warning',
            )
            penalite = 0
            nb_mois_retard = 0
            res_maj = None
        else:
            flash(
                "Impossible de générer le PDF de restitution : le calcul de la "
                "pénalité de retard légale a échoué (données de loyer ou de date "
                f"manquantes/corrompues, référence {info['identifiant']}). "
                "Vérifiez le loyer HC du bail et la date de remise des clés, "
                "puis réessayez. Si vous êtes certain qu'aucune pénalité n'est "
                "due, revenez ici et confirmez explicitement.",
                'danger',
            )
            return redirect(url_for('locatif.dg_restitution_apercu', id_locataire=id_locataire, blocage_penalite=1))

    today_str = date.today().strftime('%d/%m/%Y')

    donnees_qr = {
        'type': 'lettre_restitution_dg',
        'id_locataire': id_locataire,
        'locataire': loc['identite_complete'],

        'montant_restitue': (res_maj['total_a_restituer'] if res_maj
                             else int(rest['montant_restitue'] or 0)) / 100,
        'date_generation': datetime.now().isoformat(),
    }
    base_url = request.url_root.rstrip('/')
    qr_base64 = generer_qr_authenticite(donnees_qr, current_app.secret_key, base_url)
    code_verification = calculer_code_verification(donnees_qr, current_app.secret_key)

    nom = f"Lettre_Restitution_DG_{loc['identite_complete']}_{date.today().strftime('%Y-%m-%d')}.pdf".replace(' ', '_')
    return generer_pdf_depuis_template('dg_lettre_restitution.html', {
        'loc': loc, 'rest': rest, 'societe': societe,
        'edl_entree': edl_entree, 'edl_sortie': edl_sortie,
        'penalite': penalite, 'nb_mois_retard': nb_mois_retard,
        'maj': _contexte_majoration_lettre(res_maj, rest),
        'today': today_str, 'qr_base64': qr_base64,
        'loi_89': loi_89_s_applique_au_locataire(loc),
        'code_verification': code_verification,
        'mode_pdf': True,
    }, nom)
