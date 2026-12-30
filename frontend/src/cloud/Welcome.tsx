// What a visitor sees first: what the service is, how a workshop is connected, what stays under its control.
import { lang, tr } from "../lib/i18n";
import { Icon } from "../ui/Icon";
import { Logo } from "../ui/Shell";
import { ContractLinks } from "./Contract";
import { PublicLinks } from "./Gate";
import { usePublicConfig } from "./session";

// the interface itself, showing a sample workshop: frontend/scripts/welcome-pictures.cjs
const PICTURES = import.meta.glob<string>("./welcome/*.webp", { eager: true, import: "default", query: "?url" });
const picture = (name: string) => PICTURES[`./welcome/${name}-${lang}.webp`];

export function Welcome() {
  const cfg = usePublicConfig();
  const start = cfg?.signup === "open" && <a className="btn primary lg" href="#/signup">{tr("Créer un compte")}</a>;
  return (
    <div className="welcome">
      <header>
        <div className="brand"><Logo /> <span>PRINT <span className="os">OS</span></span></div>
        <a className="btn" href="#/login">{tr("Se connecter")}</a>
      </header>
      <section className="welcome-top">
        <div>
          <h1>{tr("Votre atelier d'impression 3D, où que vous soyez")}</h1>
          <div><p>{tr("Vos imprimantes, vos stocks, vos modèles et votre planning au même endroit, sur ordinateur et sur téléphone. Les machines restent sur votre réseau.")}</p>
          <div className="row wrap">
            {start}<a className={`btn lg${start ? "" : " primary"}`} href="#/login">{tr("Se connecter")}</a>
            {cfg && !start && <span className="muted small">{cfg.signup === "invite" ? tr("Les comptes se créent sur invitation.") : tr("Les inscriptions sont fermées.")}</span>}
          </div></div>
        </div>
        <figure>
          <img className="on-computer" src={picture("computer")} width={1280} height={800} alt={tr("Le tableau de bord : imprimantes en cours, alertes et file d'attente")} />
          <img className="on-phone" src={picture("phone")} width={390} height={860} alt={tr("Une imprimante sur le téléphone, avec sa caméra")} />
          <figcaption>{tr("Un atelier d'exemple.")}</figcaption>
        </figure>
      </section>

      <section>
        <h2>{tr("Connecter un atelier")}</h2>
        <ol className="steps-list">
          <li><Point title={tr("Créez un compte et un espace")} text={tr("Un espace correspond à un atelier : ses imprimantes, ses stocks et ses membres.")} /></li>
          <li><Point title={tr("Ouvrez PRINT OS sur un ordinateur de l'atelier")} text={tr("Il devient un Bridge : il trouve les imprimantes du réseau et transmet leur état.")}>
            {cfg?.links.download && <a href={cfg.links.download} target="_blank" rel="noreferrer">{tr("Télécharger PRINT OS")}</a>}</Point></li>
          <li><Point title={tr("Approuvez-le")} text={tr("La même empreinte s'affiche des deux côtés. Vos imprimantes apparaissent.")} /></li>
        </ol>
        <p className="muted">{tr("Machines Klipper (Moonraker), OctoPrint, PrusaLink, Elegoo SDCP, Bambu Lab en réseau local et Marlin par USB.")}</p>
      </section>

      <section>
        <h2>{tr("Tout l'atelier au même endroit")}</h2>
        <div className="welcome-list">
          <Point icon="printer" title={tr("Imprimantes en direct")} text={tr("Progression, températures, caméras, timelapses et alertes d'échec. Pause, reprise et arrêt avec confirmation.")} />
          <Point icon="calendar" title={tr("File d'attente et planning")} text={tr("Chaque pièce sur la bonne machine, à une heure où vous êtes là pour la lancer et la retirer.")} />
          <Point icon="cube" title={tr("Modèles 3D")} text={tr("Analyse et réparation, puis tranchage avec OrcaSlicer et simulation mécanique sur l'ordinateur de l'atelier.")} />
          <Point icon="flask" title={tr("Stocks et coûts")} text={tr("Filaments, résines et consommables décomptés à chaque impression, prix de revient de chaque pièce.")} />
          <Point icon="wrench" title={tr("Entretien et automatisations")} text={tr("Rappels selon les heures d'impression, e-mails, notifications et webhooks.")} />
          <Point icon="chat" title={tr("Assistant IA")} text={tr("Il répond à partir des données de l'atelier et demande votre accord avant toute action.")} />
        </div>
      </section>

      <section>
        <h2>{tr("Vos machines restent sous votre contrôle")}</h2>
        <div className="welcome-list two">
          <Point title={tr("Aucun port à ouvrir")} text={tr("C'est l'ordinateur de l'atelier qui appelle le service, jamais l'inverse.")} />
          <Point title={tr("Des droits donnés un par un")} text={tr("Commandes, impressions, caméras : chacun s'autorise et se retire sur cet ordinateur.")} />
          <Point title={tr("Les accès des machines restent chez vous")} text={tr("Les adresses et les codes des imprimantes ne quittent pas l'atelier.")} />
          <Point title={tr("Sans Internet, l'atelier continue")} text={tr("Les impressions et le suivi local ne dépendent pas du service. L'historique se complète au retour de la connexion.")} />
        </div>
      </section>

      <footer className="small muted"><span>PRINT OS Cloud</span><PublicLinks /><ContractLinks /></footer>
    </div>
  );
}

function Point({ icon, title, text, children }: { icon?: string; title: string; text: string; children?: React.ReactNode }) {
  return <div className="point">{icon && <Icon name={icon} size={18} />}<h3>{title}</h3><p>{text}</p>{children}</div>;
}
