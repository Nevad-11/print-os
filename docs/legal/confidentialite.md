# Politique de confidentialité de PRINT OS Cloud

<!-- if draft -->
> **PROJET, sans valeur juridique.** À compléter et à faire relire avant toute publication.

<!-- end -->
Version du [[date]]. Responsable du traitement : [[nom]], [[email]]. Aucun délégué à la protection des données n'est désigné.

**En bref.** Aucune publicité, aucune mesure d'audience, aucun script d'un tiers. Vos données servent à faire marcher votre atelier. Vous pouvez tout exporter et tout supprimer vous-même.

## Deux rôles

- Pour **votre compte**, la sécurité et la facturation, l'éditeur est responsable du traitement : c'est l'objet de cette page.
- Pour **ce qui est déposé dans un espace** (clients, notes, photos, films…), c'est l'atelier qui décide. L'éditeur agit pour lui, selon l'[accord de sous-traitance](sous-traitance.md).

## Ce qui est traité, pourquoi et combien de temps

| Données | Pourquoi | Base légale | Durée |
|---|---|---|---|
| Nom, adresse e-mail, langue, mot de passe (haché) | Ouvrir et protéger le compte | Contrat | Jusqu'à la suppression du compte |
| Secret du second facteur (chiffré), codes de secours (hachés) | Validation en deux étapes, si vous l'activez | Contrat | Jusqu'à sa désactivation |
| Sessions : dates, navigateur | Rester connecté, repérer un accès inconnu | Contrat, intérêt légitime | [[jours_session]] jours, ou jusqu'à la déconnexion |
| Journal de sécurité : connexions, membres, exports, adresse IP | Détecter et comprendre un abus | Intérêt légitime | [[jours_journal]] jours |
| Contenu des espaces | Rendre le service | Contrat, pour le compte de l'atelier | Jusqu'à sa suppression par l'atelier |
| Conversations avec l'assistant | Vous répondre. Les autres membres ne les voient pas ; l'exploitant du service pourrait techniquement y accéder | Contrat | Jusqu'à leur suppression |
| Adresse d'envoi des notifications de votre appareil | Vous prévenir, si vous l'acceptez | Consentement | Jusqu'à la déconnexion ou au refus |
<!-- if sells -->
| Abonnement : formule, état, identifiant chez Stripe | Facturer | Contrat, obligation légale | Jusqu'à la suppression de l'organisation ; 10 ans pour les pièces comptables |
| Résiliation ou rétractation : nom, adresse e-mail indiquée, date et heure | Y donner suite et pouvoir le prouver | Obligation légale | Jusqu'à la suppression de l'organisation |
<!-- end -->

Ce qui est supprimé l'est aussitôt dans le service, puis disparaît des sauvegardes chiffrées au plus tard 6 mois après.

Les adresses de vos imprimantes sur votre réseau, leurs codes d'accès et leurs numéros de série **restent dans votre atelier** et ne nous parviennent pas.

## Qui les reçoit

| | Quoi | Où |
|---|---|---|
| Hébergeur : [[hebergeur]] | Tout ce que contient le service | [[hebergeur_pays]] |
| Sauvegardes : [[sauvegardes]] | La même chose, chiffrée avant l'envoi | [[sauvegardes_pays]] |
| Envoi des e-mails : [[courrier]] | Votre adresse et le message | [[courrier_pays]] |
<!-- if sells -->
| Stripe, si vous payez | Ce que vous saisissez chez Stripe. Nous lui donnons un identifiant, ni votre nom ni votre adresse | Irlande, et États-Unis selon [ses engagements](https://stripe.com/fr/legal/dpa) |
<!-- end -->
| Service de notifications de votre navigateur (Google, Mozilla, Apple, Microsoft), si vous l'acceptez | Un message chiffré, qu'il ne peut pas lire | Selon le navigateur |
<!-- if leaks -->
| Have I Been Pwned | Cinq caractères de l'empreinte du mot de passe choisi : jamais le mot de passe, ni qui le demande | Réseau mondial de Cloudflare |
<!-- end -->
| Fournisseur d'IA **choisi par l'espace** | Vos questions, et les données de l'atelier utiles à la réponse | Selon ce fournisseur, sous le contrat de l'espace avec lui |
| Serveurs indiqués par l'espace (webhooks) | Ce que ses automatisations envoient | Selon l'espace |

Les données ne sont ni vendues, ni louées, ni utilisées pour entraîner une IA. Aucun autre transfert hors de l'Union européenne n'a lieu que ceux indiqués dans ce tableau.

## Cookies

Ce site n'en dépose aucun. Le service en dépose un seul, indispensable : il garde votre session ouverte. Il n'y a donc pas de bandeau de consentement.

## Vos droits

Accès, rectification, effacement, limitation, opposition, portabilité, et retrait du consentement à tout moment. L'export et la suppression se font dans les réglages, sans nous écrire. Pour le reste : [[email]], réponse sous un mois. Si les données viennent d'un espace, adressez-vous d'abord à l'atelier qui le gère.

Vous pouvez saisir la [CNIL](https://www.cnil.fr/fr/plaintes).
