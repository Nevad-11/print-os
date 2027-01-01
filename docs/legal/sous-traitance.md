# Accord de sous-traitance des données (article 28 du RGPD)

<!-- if draft -->
> **PROJET, sans valeur juridique.** À compléter et à faire relire avant toute signature.

<!-- end -->
Version du [[date]].

Entre l'atelier titulaire d'un espace (**responsable du traitement**) et [[nom]] (**sous-traitant**).

## 1. Le traitement

| | |
|---|---|
| Objet | Fournir PRINT OS Cloud |
| Durée | Celle du contrat |
| Opérations | Hébergement, consultation, calculs, envoi de messages, sauvegarde, suppression |
| Personnes | Membres de l'espace, clients et contacts de l'atelier, personnes visibles sur des photos ou des films |
| Données | Identité, coordonnées, notes, commandes, fichiers, images, journaux |
| Données sensibles | Aucune n'est attendue. L'atelier s'engage à n'en pas déposer |

## 2. Engagements du sous-traitant

1. N'agir que sur les instructions de l'atelier : ces instructions sont le contrat et les réglages de l'espace.
2. Limiter l'accès aux personnes qui en ont besoin, tenues à la confidentialité.
3. Appliquer les mesures de l'annexe et ne pas en réduire le niveau.
4. Aider l'atelier à répondre aux personnes : export et suppression sont disponibles à tout moment dans le service.
5. Signaler toute violation de données à l'atelier dans les 48 heures après en avoir eu connaissance, avec ce qui est utile à sa propre notification.
6. À la fin du contrat, laisser l'atelier exporter ses données, puis les supprimer. Les sauvegardes chiffrées s'effacent au plus tard 6 mois après.
7. Fournir les informations qui prouvent le respect de cet accord et permettre un audit : sur documents une fois par an, et sur place après une violation de données, aux frais de l'atelier.

## 3. Autres sous-traitants

L'atelier autorise ceux-ci : [[hebergeur]] (hébergement), [[sauvegardes]] (sauvegardes chiffrées), [[courrier]] (envoi des e-mails). Tout ajout ou remplacement est annoncé 30 jours avant ; l'atelier peut s'y opposer et résilier.

Le fournisseur d'IA et les serveurs de webhooks **choisis par l'atelier** agissent sous le contrat que celui-ci passe avec eux. Ils ne sont pas des sous-traitants de l'éditeur.

## 4. Lieu

Hébergement : [[hebergeur_pays]]. Sauvegardes : [[sauvegardes_pays]]. Envoi des e-mails : [[courrier_pays]]. Aucune donnée d'un espace n'est transférée hors de l'Union européenne par l'éditeur.

## 5. Engagements de l'atelier

Informer les personnes concernées, en particulier celles qu'une caméra peut filmer ; choisir qui entre dans l'espace et avec quel rôle ; ne pas déposer de données inutiles.

## Annexe : mesures de sécurité

- Chaque espace est séparé des autres par des règles de la base de données elle-même, en plus des contrôles du programme.
- Échanges en HTTPS. Le Bridge appelle le service, jamais l'inverse, et prouve son identité par une clé créée dans l'atelier.
- Mots de passe hachés (Argon2id), second facteur, tentatives limitées, sessions révocables.
- Clés des fournisseurs d'IA et secrets des seconds facteurs chiffrés (AES-256-GCM), avec une clé conservée hors de la base.
- **Les fichiers et la base ne sont pas chiffrés par le service lui-même** : ils sont protégés par les accès du serveur. Les sauvegardes, elles, sont chiffrées.
- Sauvegardes quotidiennes, chiffrées avant de quitter le serveur ; restauration essayée.
- Journal de sécurité que le service ne peut ni modifier ni effacer.
- Commandes des imprimantes en liste fermée, autorisées une à une sur l'ordinateur de l'atelier.
