"""Documentation retirée de la version publique."""
import re
import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import date, datetime

from flask import render_template, request, redirect, url_for, flash, abort
from routes.locatif._vues_contextuelles import render_operations, perimetre_dossiers
from db.documents import phrase_refus_envoi_modele

from database import (
    get_locataires, get_locataire_pour_avis,
    get_parametres_smtp, get_modeles_email, rendre_template_email,
    enregistrer_action,
    ajouter_communication, get_avis_envoi_mois,
    get_montants_appel_locataire,
    get_flux_locataire_mois,
    calculer_solde_chaine_independant,
    mode_suivi_locatif_operationnel,
    impact_mode_suivi,
)
from helpers import generer_pdf_depuis_template, cents_to_euros
from db.point_de_reprise import reprise_bloquante, message_document, refus_document
from db.ventilation_loyers import remise_flux
from db.quittances_presentation import tva_loyer_imprimee
from routes.locatif._vues_contextuelles import flash_refus_document
from . import bp

class AvisAvantReprise(ValueError):
    """Documentation retirée de la version publique."""

    def __init__(self, mois_reprise):
        super().__init__(message_document(mois_reprise))
        self.mois_reprise = mois_reprise

def _centimes(value):
    """Documentation retirée de la version publique."""
    try:
        return int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0

def _mois_canonique(mois):
    """Documentation retirée de la version publique."""
    m = re.match(r'^(\d{4})-(\d{1,2})$', str(mois or '').strip())
    if not m:
        return None
    return f"{m.group(1)}-{int(m.group(2)):02d}"

from db.quittances_presentation import MESSAGE_DOCUMENT_TAUX_INVALIDE, taux_tva_bien_valide  # noqa: E402

class AvisTauxTvaInvalide(AvisAvantReprise):
    """Documentation retirée de la version publique."""
    def __init__(self):
        ValueError.__init__(self, MESSAGE_DOCUMENT_TAUX_INVALIDE)
        self.mois_reprise = 'taux_tva_invalide'

def _calculer_montants_avis(loc, mois=None):
    """Documentation retirée de la version publique."""
    mois = _mois_canonique(mois)
    flux_mois = get_flux_locataire_mois(loc.get('id_locataire'), mois) if mois else None
    arriere = calculer_solde_chaine_independant(
        loc.get('id_locataire'), avant_mois=mois) if mois else None
    if arriere is None and mois and loc.get('id_locataire'):
        reprise = reprise_bloquante(loc['id_locataire'], mois)
        if reprise:
            raise AvisAvantReprise(reprise)
    if flux_mois:
        loyer = _centimes(flux_mois.get('loyer_hc_appele'))
        charges = _centimes(flux_mois.get('charges_appelees'))
        report = arriere if arriere is not None else _centimes(
            flux_mois.get('report_mois_precedent'))
        encaisse = _centimes(flux_mois.get('total_encaisse_reel'))
    else:
        loyer, charges = get_montants_appel_locataire(loc)
        loyer = _centimes(loyer)
        charges = _centimes(charges)
        report = arriere if arriere is not None else _centimes(
            loc.get('solde_report') or 0)
        encaisse = 0

    tva_type = (loc.get('type_activite_lmnp') or '').strip()
    taux_tva = loc.get('taux_tva') or 0
    if tva_type and taux_tva != 0:
        if not taux_tva_bien_valide(taux_tva):
            raise AvisTauxTvaInvalide()
        tva_centimes = tva_loyer_imprimee(loyer, taux_tva)
        loyer_ttc = loyer + tva_centimes
    else:
        tva_centimes = 0
        loyer_ttc = loyer

    remise = remise_flux(flux_mois) if flux_mois else 0
    total_brut = loyer_ttc + charges - remise
    total = max(0, total_brut + report - encaisse)

    if report < 0:
        report_type = 'credit'
        report_libelle = 'Trop-perçu déduit'
    elif report > 0:
        report_type = 'arriere'
        report_libelle = 'Arriéré ajouté'
    else:
        report_type = 'none'
        report_libelle = 'Aucun report'

    return {
        'loyer': loyer,
        'charges': charges,
        'tva_centimes': tva_centimes,
        'loyer_ttc': loyer_ttc,
        'remise': remise,
        'total_brut': total_brut,
        'report': report,
        'report_abs': abs(report),
        'report_type': report_type,
        'report_libelle': report_libelle,
        'encaisse': encaisse,
        'total': total,
        'taux_tva': taux_tva,
        'type_activite_lmnp': tva_type,
    }

def _calculer_date_limite(mois):
    """Documentation retirée de la version publique."""
    try:
        from datetime import date as _date
        y_int, m_int = (int(p) for p in mois.split('-')[:2])
        if m_int == 12:
            return _date(y_int + 1, 1, 1).strftime('%d/%m/%Y')
        return _date(y_int, m_int + 1, 1).strftime('%d/%m/%Y')
    except (ValueError, IndexError):
        return '1er du mois suivant'

def _avis_autorise_pour_mode(loc):
    return mode_suivi_locatif_operationnel((loc or {}).get('mode_suivi'))

def _labels_modes_locatifs():
    return [
        impact_mode_suivi('suivi_complet')['label'],
        impact_mode_suivi('suivi_locatif_limite')['label'],
    ]

def envoyer_avis_email(id_locataire, mois, force=False):
    """Documentation retirée de la version publique."""
    smtp = get_parametres_smtp()
    if not smtp.get('smtp_host') or not smtp.get('smtp_user'):
        return {'ok': False, 'erreur': smtp.get('envoi_desactive_motif') or 'Configuration SMTP manquante (voir Paramètres)'}

    loc = get_locataire_pour_avis(id_locataire)
    if not loc:
        return {'ok': False, 'erreur': 'Locataire introuvable'}
    if not _avis_autorise_pour_mode(loc):
        return {'ok': False, 'erreur': "Avis d'échéance non disponible pour ce mode de suivi"}

    dest = (loc.get('email_contact') or '').strip()
    if not dest:
        return {'ok': False, 'erreur': "Pas d'adresse email pour ce locataire"}

    mois_noms = ['', 'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin',
                 'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']
    try:
        y, m = mois.split('-')
        mois_label = f"{mois_noms[int(m)]} {y}"
    except (ValueError, IndexError):
        mois_label = mois

    try:
        montants = _calculer_montants_avis(loc, mois)
    except AvisAvantReprise as refus:
        return {'ok': False, 'erreur': str(refus)}
    loyer_hc = cents_to_euros(montants['loyer'])
    charges = cents_to_euros(montants['charges'])
    total_brut = cents_to_euros(montants['total_brut'])
    total = cents_to_euros(montants['total'])
    report = cents_to_euros(montants['report_abs'])
    deja_regle = cents_to_euros(montants['encaisse'])

    date_limite = _calculer_date_limite(mois)

    contexte = {
        'civilite':    loc.get('civilite') or 'Madame, Monsieur',
        'nom':         loc.get('identite_complete', ''),
        'mois_label':  mois_label,
        'adresse':     loc.get('adresse_complete', ''),
        'loyer_hc':    f"{loyer_hc:.2f}",
        'charges':     f"{charges:.2f}",
        'total_brut':  f"{total_brut:.2f}",
        'report':      f"{report:.2f}",
        'report_type': montants['report_type'],
        'report_libelle': montants['report_libelle'],
        'deja_regle':  f"{deja_regle:.2f}",
        'total':       f"{total:.2f}",
        'date_limite': date_limite,
        'nom_societe': loc.get('nom_societe', ''),
    }
    rendu = rendre_template_email('avis_echeance', contexte)
    if rendu and rendu.get('erreur'):

        return {'ok': False, 'erreur': phrase_refus_envoi_modele(rendu), 'modele_refuse': rendu}
    if rendu:
        sujet = rendu['sujet']
        corps = rendu['corps']
    else:

        sujet = f"Avis d'échéance {mois_label} — {loc.get('adresse_complete', '')}"
        report_ligne = ''
        if montants['report_type'] == 'credit':
            report_ligne = f"  Trop-perçu déduit : -{report:.2f} €\n"
        elif montants['report_type'] == 'arriere':
            report_ligne = f"  Arriéré ajouté    : +{report:.2f} €\n"
        if montants['encaisse'] > 0:
            report_ligne += f"  Déjà réglé        : -{deja_regle:.2f} €\n"
        corps = (
            f"Bonjour {loc.get('identite_complete', '')},\n\n"
            f"Voici votre avis d'échéance pour {mois_label} :\n\n"
            f"  Loyer HC    : {loyer_hc:.2f} €\n"
            f"  Charges     : {charges:.2f} €\n"
            f"  Sous-total  : {total_brut:.2f} €\n"
            f"{report_ligne}"
            f"  Total à régler : {total:.2f} €\n\n"
            f"Date limite de paiement : {date_limite}\n\n"
            f"Cordialement,\n{loc.get('nom_societe', '')}"
        )

    try:
        msg = MIMEMultipart()
        msg['From']    = smtp.get('smtp_from') or smtp['smtp_user']
        msg['To']      = dest
        msg['Subject'] = sujet
        msg.attach(MIMEText(corps, 'plain', 'utf-8'))

        with smtplib.SMTP(smtp['smtp_host'], int(smtp.get('smtp_port') or 587), timeout=15) as server:
            server.ehlo()
            if smtp.get('smtp_tls', '1') != '0':
                server.starttls()
            server.login(smtp['smtp_user'], smtp.get('smtp_password') or smtp.get('smtp_mdp', ''))
            server.sendmail(msg['From'], dest, msg.as_string())

        ajouter_communication(
            id_locataire=id_locataire,
            type_communication='Avis échéance email',
            objet=sujet,
            contenu=corps,
            destinataire=dest,
            envoye_par=msg['From'],
            date_communication=date.today().isoformat(),
            statut='Envoyé',
        )
        enregistrer_action('avis_email', 'locataire', id_locataire,
                           f"Avis d'échéance {mois_label} envoyé à {dest}")
        return {'ok': True, 'dest': dest}

    except smtplib.SMTPAuthenticationError:
        return {'ok': False, 'erreur': "Échec d'authentification SMTP — vérifiez les identifiants"}
    except smtplib.SMTPRecipientsRefused:
        return {'ok': False, 'erreur': f'Adresse refusée par le serveur : {dest}'}
    except smtplib.SMTPException as e:
        return {'ok': False, 'erreur': f'Erreur SMTP : {e}'}
    except Exception as e:
        return {'ok': False, 'erreur': f'Erreur inattendue : {e}'}

def _refuser_avis(id_locataire, refus, mois):
    """Documentation retirée de la version publique."""
    if isinstance(refus, AvisTauxTvaInvalide):
        flash(str(refus), 'danger')
        return redirect(url_for('locatif.avis_liste', mois=mois))
    flash_refus_document(refus_document(id_locataire, [mois]), id_locataire)
    return redirect(url_for('locatif.avis_liste', mois=mois))

@bp.route('/avis/envoyer-mois', methods=['GET', 'POST'])
def avis_envoyer_mois():
    """Documentation retirée de la version publique."""
    mois = request.args.get('mois') or request.form.get('mois') or date.today().strftime('%Y-%m')
    smtp = get_parametres_smtp()
    smtp_ok = bool(smtp.get('smtp_host') and smtp.get('smtp_user'))

    candidates = []
    for row in get_avis_envoi_mois(mois):
        candidat = dict(row)
        try:
            montants = _calculer_montants_avis(candidat, mois)
        except AvisAvantReprise as refus:
            candidat['avant_reprise'] = refus.mois_reprise
            candidat['message_reprise'] = str(refus)
            candidates.append(candidat)
            continue
        candidat['loyer_hc'] = montants['loyer']
        candidat['charges'] = montants['charges']
        candidat['total'] = montants['total']
        candidates.append(candidat)

    resultats = []
    if request.method == 'POST':
        ids_selectionnes = request.form.getlist('ids')
        for id_loc in ids_selectionnes:
            res = envoyer_avis_email(id_loc, mois, force=True)
            loc = next((c for c in candidates if c['id_locataire'] == id_loc), {})
            resultats.append({
                'id': id_loc,
                'locataire': loc.get('identite_complete', id_loc),
                'email': loc.get('email_contact', ''),
                **res,
            })
        nb_ok  = sum(1 for r in resultats if r.get('ok'))
        nb_err = len(resultats) - nb_ok
        flash(f'{nb_ok} avis envoyé(s) avec succès. {nb_err} erreur(s).',
              'success' if not nb_err else 'warning')

    return render_operations('avis_envoyer_mois.html',
                           mois=mois, candidates=candidates,
                           smtp_ok=smtp_ok, resultats=resultats,
                           today_mois=date.today().strftime('%Y-%m'))

@bp.route('/avis')
def avis_liste():
    mois = request.args.get('mois') or date.today().strftime('%Y-%m')
    locataires = []
    for loc in get_locataires('Actif'):
        loc_detail = get_locataire_pour_avis(loc['id_locataire']) or loc
        if not _avis_autorise_pour_mode(loc_detail):
            continue
        loc_affiche = {**loc, **loc_detail}
        try:
            loc_affiche['avis_montants'] = _calculer_montants_avis(loc_affiche, mois)
        except AvisAvantReprise as refus:
            loc_affiche['avis_montants'] = {'avant_reprise': refus.mois_reprise, 'message': str(refus)}
        locataires.append(loc_affiche)
    ids_dossiers, chemin_dossiers, filtres_dossiers = perimetre_dossiers()
    if ids_dossiers is not None:
        locataires = [l for l in locataires if l['id_locataire'] in ids_dossiers]
    return render_operations('avis_liste.html', locataires=locataires,
                           chemin_dossiers=chemin_dossiers, filtres_dossiers=filtres_dossiers,
                           mois=mois, today_mois=date.today().strftime('%Y-%m'),
                           modes_suivi_locatifs_labels=_labels_modes_locatifs())

@bp.route('/avis/<id_locataire>')
def avis_apercu(id_locataire):
    from datetime import date
    mois = request.args.get('mois', date.today().strftime('%Y-%m'))
    loc  = get_locataire_pour_avis(id_locataire)
    if not loc: abort(404)
    if not _avis_autorise_pour_mode(loc): abort(404)
    try:
        montants = _calculer_montants_avis(loc, mois)
    except AvisAvantReprise as refus:
        return _refuser_avis(id_locataire, refus, mois)
    today   = date.today().strftime('%d/%m/%Y')

    mois_noms = ['','Janvier','Février','Mars','Avril','Mai','Juin',
                 'Juillet','Août','Septembre','Octobre','Novembre','Décembre']
    try:
        y, m = mois.split('-')
        mois_label = f"{mois_noms[int(m)]} {y}"
    except (ValueError, IndexError, KeyError) as e:
        mois_label = mois
        logging.debug(f"Formatage mois ignoré : {e}")
    return render_template('avis_apercu.html', loc=loc,
                           mois=mois, mois_label=mois_label,
                           date_limite=_calculer_date_limite(mois),
                           loyer=montants['loyer'], charges=montants['charges'],
                           total_brut=montants['total_brut'], report=montants['report'],
                           encaisse=montants['encaisse'],
                           total=montants['total'], today=today,
                           tva_centimes=montants['tva_centimes'],
                           loyer_ttc=montants['loyer_ttc'],
                           taux_tva=montants['taux_tva'],
                           type_activite_lmnp=montants['type_activite_lmnp'],
                           report_type=montants['report_type'],
                           report_libelle=montants['report_libelle'])

@bp.route('/avis/<id_locataire>/pdf')
def avis_pdf(id_locataire):
    """Documentation retirée de la version publique."""
    from flask import current_app
    from pdf_service import calculer_code_verification, html_vers_pdf, generer_qr_authenticite, get_pdf_engine

    if not get_pdf_engine():
        flash("Aucun moteur PDF installé. Exécutez : pip install weasyprint  ou  pip install xhtml2pdf", 'danger')
        return redirect(url_for('locatif.avis_apercu', id_locataire=id_locataire))

    mois = request.args.get('mois', date.today().strftime('%Y-%m'))
    loc  = get_locataire_pour_avis(id_locataire)
    if not loc: abort(404)
    if not _avis_autorise_pour_mode(loc): abort(404)
    try:
        montants = _calculer_montants_avis(loc, mois)
    except AvisAvantReprise as refus:
        return _refuser_avis(id_locataire, refus, mois)
    today_str = date.today().strftime('%d/%m/%Y')
    mois_noms = ['','Janvier','Février','Mars','Avril','Mai','Juin',
                 'Juillet','Août','Septembre','Octobre','Novembre','Décembre']
    try:
        y, m = mois.split('-')
        mois_label = f"{mois_noms[int(m)]} {y}"
    except (ValueError, IndexError, KeyError) as e:
        mois_label = mois
        logging.debug(f"Formatage mois ignoré : {e}")

    donnees_qr = {
        'type': 'avis_echeance',
        'id_locataire': id_locataire,
        'mois': mois,
        'locataire': loc['identite_complete'],
        'montant_total': float(montants['total']),
        'date_generation': datetime.now().isoformat(),
    }
    base_url = request.url_root.rstrip('/')
    qr_base64 = generer_qr_authenticite(donnees_qr, current_app.secret_key, base_url)
    code_verification = calculer_code_verification(donnees_qr, current_app.secret_key)

    nom = f"Avis_{loc['identite_complete']}_{mois}.pdf".replace(' ', '_')
    return generer_pdf_depuis_template('avis_apercu.html', {
        'loc': loc, 'mois': mois, 'mois_label': mois_label,
        'date_limite': _calculer_date_limite(mois),
        'loyer': montants['loyer'], 'charges': montants['charges'],
        'total_brut': montants['total_brut'], 'report': montants['report'],
        'encaisse': montants['encaisse'],
        'total': montants['total'],
        'today': today_str, 'qr_base64': qr_base64,
        'code_verification': code_verification,
        'mode_pdf': True,
        'tva_centimes': montants['tva_centimes'],
        'loyer_ttc': montants['loyer_ttc'],
        'taux_tva': montants['taux_tva'],
        'type_activite_lmnp': montants['type_activite_lmnp'],
        'report_type': montants['report_type'],
        'report_libelle': montants['report_libelle'],
    }, nom)

@bp.route('/avis/<id_locataire>/email', methods=['POST'])
def avis_envoyer_email(id_locataire):
    """Documentation retirée de la version publique."""
    mois = request.form.get('mois') or date.today().strftime('%Y-%m')
    refus = refus_document(id_locataire, [mois])
    if refus:
        flash_refus_document(refus, id_locataire)
        return redirect(url_for('locatif.avis_liste', mois=mois))
    res  = envoyer_avis_email(id_locataire, mois, force=True)
    if res.get('ok'):
        flash(f"Avis d'échéance envoyé à {res['dest']}.", 'success')
    else:
        if res.get('modele_refuse'):
            flash(phrase_refus_envoi_modele(res['modele_refuse'], avec_lien=True), 'danger')
        else:
            flash(f"Erreur d'envoi : {res.get('erreur', 'Erreur inconnue')}", 'danger')
    return redirect(url_for('locatif.avis_apercu', id_locataire=id_locataire, mois=mois))
