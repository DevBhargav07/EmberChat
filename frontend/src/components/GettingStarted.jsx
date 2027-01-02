import { useState } from "react";
import { Link } from "react-router-dom";
import { ChevronRight, X } from "lucide-react";
import InfoTip from "./InfoTip";
import { useAuth } from "../context/AuthContext";

// Steps shown to a user until they dismiss the guide. Stored per user so a
// new account on the same browser also gets the guide.
const GUIDE_STEPS = [
  {
    title: "Choose who can see you",
    text: "Open Visibility and pick Everyone, Selected Regions, or Nobody.",
    to: "/chat/visibility",
    action: "Open Visibility",
  },
  {
    title: "Pick your regions",
    text: "Open Regions to see all regions. Ask a superuser for a new one.",
    to: "/regions",
    action: "Open Regions",
  },
  {
    title: "Start a chat",
    text: "Open Chat, switch to People, and pick a person. Messages last 24 hours.",
    to: "/chat",
    action: "Open Chat",
  },
  {
    title: "Check your profile",
    text: "Profile shows your groups and permissions.",
    to: "/profile",
    action: "Open Profile",
  },
];

const GUIDE_SECTIONS = [
  [
    "Who can find you:",
    "Visibility has three modes. Everyone lets all public members find you. Selected Regions lets only people in your regions find you. Nobody hides you and turns off sending.",
  ],
  [
    "Who can chat with you:",
    "You and the other person must match visibility and region settings. If you do not match, sending is off until the settings match again. You can still read old messages.",
  ],
  [
    "Regions:",
    "A region groups people by place or team. If you need a region that is not in the list, send a request. A superuser approves or rejects it.",
  ],
  [
    "Messages:",
    "Messages arrive in real time and are deleted 24 hours after they are sent. One tick means sent. Two ticks mean received or seen.",
  ],
  [
    "Admin pages:",
    "The Users page needs the view_users permission. Groups & Permissions needs change_groups. Superusers can open every page.",
  ],
];

export default function GettingStarted() {
  const { userId } = useAuth();
  const storageKey = `emberchat_guide_seen_${userId || "guest"}`;
  const [dismissed, setDismissed] = useState(() => {
    try {
      return localStorage.getItem(storageKey) === "1";
    } catch {
      return true;
    }
  });

  if (dismissed) return null;

  const dismiss = () => {
    try {
      localStorage.setItem(storageKey, "1");
    } catch {
      /* storage blocked: hide for this visit only */
    }
    setDismissed(true);
  };

  return (
    <section className="getting-started" aria-label="Getting started guide">
      <div className="getting-started-head">
        <div className="title-with-info">
          <h2>New here? Start with these steps</h2>
          <InfoTip
            title="Getting started"
            text="A short guide to the four things every new member should do first."
            sections={GUIDE_SECTIONS}
          />
        </div>
        <button type="button" className="getting-started-dismiss" onClick={dismiss}>
          <X size={14} />
          Got it
        </button>
      </div>

      <ol className="getting-started-steps">
        {GUIDE_STEPS.map((step, index) => (
          <li key={step.title} className="getting-started-step">
            <div className="getting-started-step-title">
              <span className="getting-started-num">{index + 1}</span>
              <h3>{step.title}</h3>
            </div>
            <p>{step.text}</p>
            <Link to={step.to} className="getting-started-link" onClick={dismiss}>
              {step.action}
              <ChevronRight size={14} />
            </Link>
          </li>
        ))}
      </ol>
    </section>
  );
}
