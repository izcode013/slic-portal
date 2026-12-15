"""
SLIC Portal layout screens (Streamlit) — matches SLIC_Portal_Layout_Spec.md.
Uses flat fleet registry (group by rig_id). UI labels say Rigs (never Fleet).
Alarms/Collector are placeholders.
"""
from __future__ import annotations

import html
import re
from typing import Callable

import streamlit as st

from slicbot import ai, logdb, plc
from slicportal import fleet, fleetdb, knowledge

NAVY = "#14213D"
ORANGE_LIGHT = "#F28C3A"
BG = "#EEF1F5"
BORDER = "#DCE1EA"
MUTED = "#4A5672"
OK = "#22c55e"
BAD = "#ef4444"
# Oil-derrick silhouette used as a CSS mask on rail rig icons.
_DERRICK_MASK = (
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E"
    "%3Cpath fill='black' d='M12 1.1l2.15 5.6H9.85L12 1.1zm-3.7 6.3h7.4L19.2 22h-2.45l-1-3.4H8.25l-1 3.4H4.8"
    "L8.3 7.4zM10.15 8.7v5.5h3.7V8.7h-3.7zm-2.2 6.8h8.1v1.35h-8.1V15.5z'/%3E%3C/svg%3E\")"
)
# Magnifying glass for collapsed-rail search affordance.
_SEARCH_MASK = (
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E"
    "%3Cpath fill='black' d='M10.5 3a7.5 7.5 0 015.95 12.1l4.22 4.23-1.41 1.41-4.23-4.22A7.5 7.5 0 1110.5 3zm0 "
    "2a5.5 5.5 0 100 11 5.5 5.5 0 000-11z'/%3E%3C/svg%3E\")"
)

PORTAL_CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600;700&family=Geist+Mono:wght@400;500&display=swap');
:root, html[data-slic-theme="dark"] {{
  --background: #0A0A0A; --foreground: #FAFAFA;
  --card: #171717; --card-foreground: #FAFAFA;
  --popover: #171717; --popover-foreground: #FAFAFA;
  --primary: #E5E5E5; --primary-foreground: #171717;
  --secondary: #262626; --secondary-foreground: #FAFAFA;
  --muted: #262626; --muted-foreground: #A1A1A1;
  --accent: #262626; --accent-foreground: #FAFAFA;
  --destructive: #FF6467;
  --border: rgba(255,255,255,0.10); --input: rgba(255,255,255,0.15); --ring: #737373;
  --sidebar: #171717; --sidebar-foreground: #FAFAFA;
  --sidebar-accent: #262626; --sidebar-border: rgba(255,255,255,0.10);
  --scrollbar: rgba(255,255,255,0.20); --scrollbar-hover: rgba(255,255,255,0.35);
  --ok-bg: rgba(34,197,94,0.15); --ok-fg: #4ADE80;
  --warn-bg: rgba(245,158,11,0.15); --warn-fg: #FBBF24;
  --bad-fg: #F87171;
  --radius: 0.625rem;
}}
html[data-slic-theme="light"] {{
  --background: #FFFFFF; --foreground: #0A0A0A;
  --card: #FFFFFF; --card-foreground: #0A0A0A;
  --popover: #FFFFFF; --popover-foreground: #0A0A0A;
  --primary: #171717; --primary-foreground: #FAFAFA;
  --secondary: #F5F5F5; --secondary-foreground: #171717;
  --muted: #F5F5F5; --muted-foreground: #737373;
  --accent: #F5F5F5; --accent-foreground: #171717;
  --destructive: #E7000B;
  --border: #E5E5E5; --input: #E5E5E5; --ring: #A1A1A1;
  --sidebar: #FAFAFA; --sidebar-foreground: #0A0A0A;
  --sidebar-accent: #F5F5F5; --sidebar-border: #E5E5E5;
  --scrollbar: rgba(0,0,0,0.18); --scrollbar-hover: rgba(0,0,0,0.32);
  --ok-bg: #DCFCE7; --ok-fg: #15803D;
  --warn-bg: #FEF3C7; --warn-fg: #B45309;
  --bad-fg: #DC2626;
}}
:root {{
  --slic-navy: {NAVY}; --slic-orange-light: {ORANGE_LIGHT};
  --slic-bg: {BG}; --slic-border: {BORDER}; --slic-muted: {MUTED};
  --slic-ok: {OK}; --slic-bad: {BAD};
}}
html, body, [data-testid="stAppViewContainer"] {{
  background: var(--background) !important;
  color: var(--foreground);
  font-family: Geist, Inter, system-ui, sans-serif;
}}
[data-testid="stHeader"] {{ background: transparent; }}
.block-container {{ padding-top: 1rem !important; max-width: 1200px; }}
/* Style/script-only blocks are 0px tall but still take a flex gap each; when their count
   above the page changes during a rerun, everything below jumps. Take them out of flow. */
[data-testid="stElementContainer"]:has(> [data-testid="stHtml"], [data-testid="stMarkdownContainer"]):not(:has(:is([data-testid="stHtml"], [data-testid="stMarkdownContainer"]) > :not(style, script, link, [hidden], div:empty))) {{
  display: none !important;
}}
/* Keep the scrollbar's space reserved so short and long pages don't shift sideways. */
[data-testid="stMain"] {{
  scrollbar-gutter: stable;
}}
/* Rig section tabs / Rigs search row: sticky in flow — sits right under the data bar
   and stays there while the page scrolls (no spacer, so no gap). The wrapper rule
   covers Streamlit versions that wrap keyed containers in stLayoutWrapper. */
[data-testid="stLayoutWrapper"]:has(> .st-key-slic_rig_tabs),
[data-testid="stLayoutWrapper"]:has(> .st-key-slic_fleet_searchbar),
.st-key-slic_rig_tabs,
.st-key-slic_fleet_searchbar {{
  position: sticky !important;
  top: 0;
  z-index: 1000004 !important;
  background: var(--background) !important;
}}
[data-testid="stLayoutWrapper"]:has(> .st-key-slic_rig_tabs) {{
  margin-top: var(--slic-sticky-mt-slic_rig_tabs, 0px) !important;
}}
[data-testid="stLayoutWrapper"]:has(> .st-key-slic_fleet_searchbar) {{
  margin-top: var(--slic-sticky-mt-slic_fleet_searchbar, 0px) !important;
}}
.st-key-slic_rig_tabs,
.st-key-slic_fleet_searchbar {{
  margin: 0 !important;
  padding: 0.5rem 0 !important;
  border-bottom: 1px solid var(--border) !important;
  box-sizing: border-box !important;
}}
.st-key-slic_fleet_searchbar [data-testid="stHorizontalBlock"] {{
  align-items: center !important;
}}
.st-key-slic_fleet_searchbar [data-testid="stElementContainer"] {{
  margin: 0 !important;
}}
/* Clear fixed footers (PLC / AI status strips) so the last row is fully visible */
.slic-page-bottom-room {{
  height: 6rem;
}}
.st-key-slic_rig_tabs [data-testid="stElementContainer"] {{
  margin: 0 !important;
}}
.st-key-slic_rig_tabs {{
  padding: 0.35rem 0 0.3rem !important;
  gap: 0.3rem !important;
}}
.st-key-slic_rig_tabs [data-testid="stElementContainer"]:has([data-testid="stButtonGroup"]),
.st-key-slic_rig_tabs [data-testid="stButtonGroup"],
.st-key-slic_rig_tabs [data-testid="stButtonGroup"] > div {{
  width: 100% !important;
  max-width: none !important;
}}
.st-key-slic_rig_tabs [data-testid="stButtonGroup"] > div {{
  display: flex !important;
  flex-wrap: nowrap !important;
}}
.st-key-slic_rig_tabs [data-testid="stButtonGroup"] button {{
  flex: 1 1 0 !important;
  min-width: 0 !important;
  min-height: 2.2rem !important;
  height: 2.2rem !important;
  padding: 0 0.75rem !important;
}}
.st-key-slic_rig_tabs [data-testid="stButtonGroup"] button p,
.st-key-slic_rig_tabs [data-testid="stButtonGroup"] button div {{
  font-size: 0.95rem !important;
  font-weight: 600 !important;
}}
/* Claude-style chat: one centered reading column for messages and the ask box */
.st-key-slic_portal_chat_head,
.st-key-slic_portal_chat_pane {{
  max-width: 48rem !important;
  margin-left: auto !important;
  margin-right: auto !important;
  width: 100% !important;
}}
[data-testid="stBottom"] .st-key-slic_portal_composer {{
  max-width: 48rem !important;
  margin-left: auto !important;
  margin-right: auto !important;
}}
.st-key-slic_portal_chat_head [data-testid="stPopoverButton"] {{
  white-space: nowrap !important;
}}
/* Document open: pane docks right, chat column centers in the space that is left */
.st-key-slic_doc_panel {{
  position: fixed !important;
  top: var(--slic-topbar-h, 4.15rem) !important;
  right: 0 !important;
  bottom: 0 !important;
  width: min(46vw, 56rem) !important;
  z-index: 1000005 !important;
  display: flex !important;
  flex-direction: column !important;
  gap: 0.35rem !important;
  padding: 0.5rem 0.75rem 0.75rem !important;
  margin: 0 !important;
  background: var(--card) !important;
  border-left: 1px solid var(--border) !important;
  box-shadow: -8px 0 24px rgba(0,0,0,0.3) !important;
  box-sizing: border-box !important;
}}
.st-key-slic_doc_panel [data-testid="stElementContainer"]:has(.slic-doc-view) {{
  flex: 1 1 auto !important;
  min-height: 0 !important;
  display: flex !important;
  flex-direction: column !important;
}}
.st-key-slic_doc_panel [data-testid="stElementContainer"]:has(.slic-doc-view) > div {{
  flex: 1 1 auto !important;
  height: 100% !important;
  min-height: 0 !important;
}}
.slic-doc-view {{
  width: 100%;
  height: 100%;
  min-height: 20rem;
  background: var(--muted);
  border-radius: 0.5rem;
  overflow: hidden;
}}
.slic-doc-view iframe {{
  width: 100% !important;
  height: 100% !important;
  border: 0 !important;
  display: block !important;
}}
.slic-doc-title {{
  font-weight: 600;
  font-size: 0.95rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
/* Motion. Keyframes end at transform:none: any transform left on an element turns it
   into the containing block for position:fixed children. */
@keyframes slic-page-in {{
  from {{ opacity: 0; }}
  to {{ opacity: 1; }}
}}
@keyframes slic-panel-in {{
  from {{ opacity: 0.4; transform: translateX(100%); }}
  to {{ opacity: 1; transform: none; }}
}}
/* Keyed page bodies mount fresh on navigation, so this plays once per page/tab/rig
   and not on ordinary reruns. */
.st-key-slic_page_fleet,
[class*="st-key-slic_rig_overview_body"],
.st-key-slic_portal_chat_pane {{
  animation: slic-page-in 240ms cubic-bezier(0.22, 1, 0.36, 1) both;
}}
@keyframes slic-panel-out {{
  from {{ opacity: 1; transform: none; }}
  to {{ opacity: 0; transform: translateX(100%); }}
}}
.st-key-slic_kb_drawer,
.st-key-slic_doc_panel {{
  animation: slic-panel-in 240ms cubic-bezier(0.22, 1, 0.36, 1) both;
}}
html.slic-kb-closing .st-key-slic_kb_drawer,
html.slic-doc-closing .st-key-slic_doc_panel {{
  animation: slic-panel-out 200ms cubic-bezier(0.4, 0, 1, 1) forwards !important;
  pointer-events: none !important;
}}
/* Streamlit dims the previous screen while a rerun runs; that reads as lag. Keep it
   at full strength and let the new content replace it. */
[data-testid="stMain"] [data-stale="true"],
[data-testid="stSidebar"] [data-stale="true"],
[data-testid="stBottom"] [data-stale="true"] {{
  opacity: 1 !important;
  transition: none !important;
}}
/* On a page change the old page fades out instead of being shoved around while the new
   layout (data bar on/off, other tab bar) is swapped in piece by piece, then fades back in.
   Streamlit reuses the old containers, so they are not reliably marked stale. */
[data-testid="stMainBlockContainer"],
[data-testid="stBottom"] {{
  transition: opacity 160ms ease-out;
}}
html.slic-nav [data-testid="stMainBlockContainer"],
html.slic-nav [data-testid="stBottom"] {{
  opacity: 0 !important;
  transition: opacity 90ms ease-out !important;
}}
@media (prefers-reduced-motion: reduce) {{
  .st-key-slic_page_fleet,
  [class*="st-key-slic_rig_overview_body"],
  .st-key-slic_portal_chat_pane,
  .st-key-slic_kb_drawer,
  .st-key-slic_doc_panel {{
    animation: none !important;
    transition: none !important;
  }}
}}
/* Knowledge base: chevron tab on the right edge, slides out a drawer */
.st-key-slic_kb_toggle_box {{
  position: fixed !important;
  left: -9999px !important;
  top: 0 !important;
  width: 1px !important;
  height: 1px !important;
  overflow: hidden !important;
}}
#slic-kb-edge {{
  position: fixed;
  top: 50%;
  right: var(--slic-kb-edge-right, 0px);
  transform: translateY(-50%);
  z-index: 1000006;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 1.5rem;
  height: 3.25rem;
  padding: 0;
  margin: 0;
  border: 1px solid var(--border);
  border-right: none;
  border-radius: var(--radius) 0 0 var(--radius);
  background: var(--card);
  color: var(--muted-foreground);
  box-shadow: -2px 0 8px rgba(0,0,0,0.15);
  cursor: pointer;
  transition: right 220ms cubic-bezier(0.22, 1, 0.36, 1), border-radius 220ms ease,
              background 150ms ease, color 150ms ease;
}}
#slic-kb-edge.is-open {{
  /* Centered on the drawer's left border */
  transform: translate(50%, -50%);
  border-right: 1px solid var(--border);
  border-radius: 999px;
}}
#slic-kb-edge.is-open svg {{
  transform: rotate(180deg);
}}
#slic-kb-edge:hover {{
  background: var(--accent);
  color: var(--foreground);
}}
.st-key-slic_kb_drawer {{
  position: fixed !important;
  top: var(--slic-topbar-h, 4.15rem) !important;
  right: 0 !important;
  bottom: 0 !important;
  width: min(20rem, 85vw) !important;
  z-index: 1000004 !important;
  flex-wrap: nowrap !important;
  gap: 0.2rem !important;
  padding: 0.5rem 0.65rem 0.75rem !important;
  margin: 0 !important;
  overflow-y: auto !important;
  background: var(--card) !important;
  border-left: 1px solid var(--border) !important;
  box-shadow: -8px 0 24px rgba(0,0,0,0.3) !important;
  box-sizing: border-box !important;
}}
.st-key-slic_doc_head {{
  flex-wrap: nowrap !important;
  align-items: center !important;
  gap: 0.25rem !important;
}}
.st-key-slic_doc_head > [data-testid="stElementContainer"] {{
  width: auto !important;
  flex: 0 0 auto !important;
}}
.st-key-slic_doc_head > [data-testid="stElementContainer"]:has(.slic-doc-title) {{
  flex: 1 1 auto !important;
  min-width: 0 !important;
}}
.st-key-slic_doc_head [data-testid="stMarkdownContainer"] {{
  margin: 0 !important;
}}
.st-key-slic_doc_dl button,
.st-key-slic_doc_close button {{
  width: 2.5rem !important;
  min-width: 2.5rem !important;
  height: 2.5rem !important;
  min-height: 2.5rem !important;
  padding: 0 !important;
  display: inline-flex !important;
  align-items: center !important;
  justify-content: center !important;
  background: transparent !important;
  border: none !important;
  border-radius: var(--radius) !important;
  box-shadow: none !important;
  color: var(--foreground) !important;
}}
.st-key-slic_doc_dl button [data-testid="stIconMaterial"],
.st-key-slic_doc_close button [data-testid="stIconMaterial"] {{
  font-size: 1.5rem !important;
}}
.st-key-slic_doc_close button:hover {{
  background: var(--accent) !important;
}}
.st-key-slic_doc_dl button:hover {{
  background: var(--accent) !important;
}}
.slic-kb-drawer-title {{
  font-weight: 600;
  font-size: 0.95rem;
  color: var(--foreground);
}}
.slic-kb-group {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 0.55rem 0.4rem 0.1rem;
  font-size: 0.72rem;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--muted-foreground);
}}
.slic-kb-group span {{
  font-weight: 500;
}}
.st-key-slic_kb_drawer [class*="st-key-slic_kb_doc_"] button {{
  justify-content: flex-start !important;
  min-height: 2rem !important;
  padding: 0.25rem 0.5rem !important;
  border-radius: calc(var(--radius) - 2px) !important;
  color: var(--foreground) !important;
}}
.st-key-slic_kb_drawer_head {{
  position: sticky !important;
  top: -0.5rem !important;
  z-index: 2 !important;
  background: var(--card) !important;
  padding: 0.25rem 0 !important;
  flex-wrap: nowrap !important;
  align-items: center !important;
  gap: 0.35rem !important;
}}
.st-key-slic_kb_drawer_head [data-testid="stElementContainer"] {{
  width: auto !important;
}}
.st-key-slic_kb_drawer_head [data-testid="stMarkdownContainer"] {{
  margin: 0 !important;
}}
.slic-kb-drawer-title {{
  line-height: 2rem;
}}
.st-key-slic_kb_tab_close button {{
  min-height: 2rem !important;
  height: 2rem !important;
  padding: 0 0.4rem !important;
}}
.st-key-slic_kb_drawer [class*="st-key-slic_kb_doc_"] button > div,
.st-key-slic_kb_drawer [class*="st-key-slic_kb_doc_"] button > div > span {{
  justify-content: flex-start !important;
  min-width: 0 !important;
  max-width: 100% !important;
}}
.st-key-slic_kb_drawer [class*="st-key-slic_kb_doc_"] button > div {{
  width: 100% !important;
}}
.st-key-slic_kb_drawer [class*="st-key-slic_kb_doc_"] button p {{
  white-space: nowrap !important;
  overflow: hidden !important;
  text-overflow: ellipsis !important;
  text-align: left !important;
  font-size: 0.85rem !important;
}}
.st-key-slic_kb_drawer [class*="st-key-slic_kb_doc_"] button [data-testid="stIconMaterial"] {{
  color: var(--muted-foreground) !important;
}}
.st-key-slic_kb_drawer [class*="st-key-slic_kb_doc_"] button:hover {{
  background: var(--accent) !important;
}}
/* Content makes room for an open side panel. The :not(closing) guard lets it slide
   back while the panel animates out, before Streamlit removes it. */
[class*="st-key-slic_rig_overview_body"],
.st-key-slic_portal_chat_pane,
[data-testid="stLayoutWrapper"]:has(> .st-key-slic_rig_tabs),
[data-testid="stBottom"] .st-key-slic_portal_composer {{
  transition: margin-left 220ms cubic-bezier(0.22, 1, 0.36, 1),
              margin-right 220ms cubic-bezier(0.22, 1, 0.36, 1),
              max-width 220ms cubic-bezier(0.22, 1, 0.36, 1) !important;
}}
html:has(.st-key-slic_kb_drawer):not(.slic-kb-closing) [class*="st-key-slic_rig_overview_body"] {{
  margin-right: calc(min(20rem, 85vw) + 1rem) !important;
  margin-left: 0 !important;
  max-width: none !important;
  width: auto !important;
}}
html:has(.st-key-slic_kb_drawer):not(.slic-kb-closing) .st-key-slic_portal_chat_pane {{
  max-width: 48rem !important;
  width: auto !important;
  margin-left: max(0px, calc((100% - min(20rem, 85vw) - 1rem - 48rem) / 2)) !important;
  margin-right: calc(min(20rem, 85vw) + 1rem + max(0px, calc((100% - min(20rem, 85vw) - 1rem - 48rem) / 2))) !important;
}}
html:has(.st-key-slic_kb_drawer):not(.slic-kb-closing) [data-testid="stLayoutWrapper"]:has(> .st-key-slic_rig_tabs) {{
  margin-right: calc(min(20rem, 85vw) + 1rem) !important;
  width: auto !important;
  max-width: calc(100% - min(20rem, 85vw) - 1rem) !important;
}}
html:has(.st-key-slic_kb_drawer) [data-testid="stLayoutWrapper"] > .st-key-slic_rig_tabs {{
  margin-right: 0 !important;
}}
html:has(.st-key-slic_doc_panel):not(.slic-doc-closing) [class*="st-key-slic_rig_overview_body"],
html:has(.st-key-slic_doc_panel):not(.slic-doc-closing) .st-key-slic_portal_chat_head,
html:has(.st-key-slic_doc_panel):not(.slic-doc-closing) .st-key-slic_portal_chat_pane,
html:has(.st-key-slic_doc_panel):not(.slic-doc-closing) .st-key-slic_rig_tabs {{
  margin-right: calc(min(46vw, 56rem) + 1rem) !important;
  margin-left: 0 !important;
  max-width: none !important;
  width: auto !important;
}}
html:has(.st-key-slic_doc_panel):not(.slic-doc-closing) [data-testid="stBottom"] .st-key-slic_portal_composer {{
  max-width: none !important;
  margin: 0 1rem !important;
}}
/* Leave room under messages so the taller fixed composer does not clip them */
.st-key-slic_portal_chat_pane {{
  padding-bottom: 8rem !important;
}}
[data-testid="stMain"] [data-testid="stChatMessage"],
[data-testid="stMain"] [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"],
[data-testid="stMain"] [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] p {{
  overflow: visible !important;
  max-height: none !important;
  line-height: 1.5 !important;
  white-space: normal !important;
}}
[data-testid="stMain"] .block-container {{
  padding-bottom: 2rem !important;
}}
section[data-testid="stSidebar"],
section[data-testid="stSidebar"] > div,
section[data-testid="stSidebar"] [data-testid="stSidebarContent"],
section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
  background: var(--sidebar) !important;
}}
section[data-testid="stSidebar"] * {{ color: var(--sidebar-foreground) !important; }}
section[data-testid="stSidebar"] .stCaption {{ color: var(--muted-foreground) !important; }}
/* Skinny sidebar scrollbar (expanded only) */
section[data-testid="stSidebar"],
section[data-testid="stSidebar"] *,
section[data-testid="stSidebar"] [data-testid="stSidebarContent"],
section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
  scrollbar-width: thin !important;
  scrollbar-color: var(--scrollbar) transparent !important;
}}
section[data-testid="stSidebar"]::-webkit-scrollbar,
section[data-testid="stSidebar"] *::-webkit-scrollbar {{
  width: 4px !important;
  height: 4px !important;
}}
section[data-testid="stSidebar"]::-webkit-scrollbar-track,
section[data-testid="stSidebar"] *::-webkit-scrollbar-track {{
  background: transparent !important;
}}
section[data-testid="stSidebar"]::-webkit-scrollbar-thumb,
section[data-testid="stSidebar"] *::-webkit-scrollbar-thumb {{
  background: var(--scrollbar) !important;
  border-radius: 999px !important;
  border: none !important;
}}
section[data-testid="stSidebar"]::-webkit-scrollbar-thumb:hover,
section[data-testid="stSidebar"] *::-webkit-scrollbar-thumb:hover {{
  background: var(--scrollbar-hover) !important;
}}
/* Collapsed: hide scrollbar so icons can sit dead-center */
html.slic-rail-collapsed section[data-testid="stSidebar"],
html.slic-rail-collapsed section[data-testid="stSidebar"] *,
html.slic-rail-collapsed section[data-testid="stSidebar"] [data-testid="stSidebarContent"],
html.slic-rail-collapsed section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
  scrollbar-width: none !important;
  -ms-overflow-style: none !important;
}}
html.slic-rail-collapsed section[data-testid="stSidebar"]::-webkit-scrollbar,
html.slic-rail-collapsed section[data-testid="stSidebar"] *::-webkit-scrollbar {{
  width: 0 !important;
  height: 0 !important;
  display: none !important;
}}
/* Sticky left-rail header: logo, collapse, search stay on screen while rigs scroll */
[data-testid="stSidebar"] .st-key-slic_portal_rail_header {{
  position: sticky !important;
  top: 0 !important;
  z-index: 40 !important;
  background: var(--sidebar) !important;
  padding: 0.1rem 0 0.45rem 0 !important;
  margin: 0 0 0.2rem 0 !important;
  box-shadow: none !important;
  border-bottom: 1px solid var(--sidebar-border) !important;
}}
[data-testid="stSidebar"] .st-key-slic_portal_rail_header,
[data-testid="stSidebar"] .st-key-slic_portal_rail_header [data-testid="stVerticalBlock"],
[data-testid="stSidebar"] .st-key-slic_portal_rail_header [data-testid="stElementContainer"],
[data-testid="stSidebar"] .st-key-slic_portal_rail_header [data-testid="stElementContainer"]:has(.slic-rail-head) {{
  height: auto !important;
  min-height: 0 !important;
  max-height: none !important;
  overflow: visible !important;
}}
[data-testid="stSidebar"] .st-key-slic_portal_rail_header > div {{
  gap: 0.15rem !important;
  background: var(--sidebar) !important;
}}
/* Brand + hard reset + collapse share one compact row */
.st-key-slic_portal_brand_row {{
  margin: 0.05rem 0 0 !important;
  padding: 0 !important;
}}
.st-key-slic_portal_brand_row [data-testid="stHorizontalBlock"] {{
  gap: 0.15rem !important;
  align-items: center !important;
}}
.st-key-slic_portal_brand_row .slic-brand {{
  margin: 0 !important;
}}
/* Brand is a link home: invisible button stretched over the wordmark */
.st-key-slic_portal_brand_link {{
  position: relative !important;
  gap: 0 !important;
  width: fit-content !important;
}}
.st-key-slic_portal_brand_link .st-key-slic_portal_brand_home div,
.st-key-slic_portal_brand_link [data-testid="stElementContainer"]:has(.st-key-slic_portal_brand_home),
.st-key-slic_portal_brand_link [data-testid="stElementContainer"]:has(button) {{
  position: static !important;
  margin: 0 !important;
  height: 0 !important;
  min-height: 0 !important;
}}
.st-key-slic_portal_brand_link button {{
  position: absolute !important;
  inset: 0 !important;
  width: 100% !important;
  height: 100% !important;
  min-height: 0 !important;
  padding: 0 !important;
  margin: 0 !important;
  border: none !important;
  background: transparent !important;
  cursor: pointer !important;
  z-index: 3 !important;
}}
.st-key-slic_portal_brand_link button * {{
  opacity: 0 !important;
}}
.st-key-slic_portal_hard_reset button {{
  min-height: 2.1rem !important;
  height: 2.1rem !important;
  min-width: 2.1rem !important;
  width: 2.1rem !important;
  padding: 0 !important;
  border-radius: 0.55rem !important;
  background: transparent !important;
  border: 1px solid var(--sidebar-border) !important;
  color: var(--sidebar-foreground) !important;
}}
.st-key-slic_portal_hard_reset button:hover {{
  background: var(--sidebar-accent) !important;
  border-color: var(--ring) !important;
}}
.st-key-slic_portal_hard_reset button p {{
  display: none !important;
}}
.st-key-slic_portal_brand_row [data-slic-rail-toggle] {{
  border: none !important;
  background: transparent !important;
  color: var(--sidebar-foreground) !important;
  cursor: pointer;
  min-height: 2.1rem !important;
  min-width: 2.1rem !important;
  width: 2.1rem !important;
  height: 2.1rem !important;
  border-radius: 0.55rem;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
  padding: 0 !important;
}}
.st-key-slic_portal_brand_row [data-slic-rail-toggle]:hover {{
  background: var(--sidebar-accent) !important;
}}
.slic-rail-head.slic-portal-brand-row {{
  height: 2.6rem !important; min-height: 2.6rem !important; max-height: 2.6rem !important;
  margin: 0.05rem 0 0 !important;
  padding: 0 0.1rem !important;
  overflow: visible !important;
}}
/* Pull search up tight under the brand row */
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.slic-rail-head.slic-portal-brand-row) {{
  margin-bottom: 0 !important; padding-bottom: 0 !important;
}}
[data-testid="stSidebar"] .st-key-portal_nav_rig_search {{
  margin-top: -0.15rem !important;
  margin-bottom: 0 !important;
  background: var(--sidebar) !important;
}}
.slic-rail-rig-empty {{
  font-size: 0.78rem !important;
  color: var(--muted-foreground) !important;
  padding: 0.35rem 0.25rem !important;
}}
/* Cursor-style unified composer: context + ask + pills = one card */
[data-testid="stBottom"] {{
  background: transparent !important;
  padding: 0 0.75rem 0.65rem !important;
}}
[data-testid="stBottom"] > div {{
  background: var(--background) !important;
}}
[data-testid="stBottom"] [data-testid="stBottomBlockContainer"] {{
  background: var(--background) !important;
  padding: 0 !important;
  max-width: 920px !important;
  margin: 0 auto !important;
}}
.st-key-slic_portal_composer {{
  position: relative !important;
  display: block !important;
  border-radius: 1rem !important;
  background: var(--card) !important;
  border: 1px solid var(--input) !important;
  box-shadow: 0 1px 2px rgba(0,0,0,0.05), 0 8px 24px rgba(0,0,0,0.12) !important;
  overflow: visible !important;
  padding: 0 !important;
  margin: 0 !important;
}}
.st-key-slic_portal_composer > div,
.st-key-slic_portal_composer [data-testid="stVerticalBlock"] {{
  gap: 0 !important;
}}
.st-key-slic_portal_composer [data-testid="stElementContainer"] {{
  margin: 0 !important;
  padding: 0 !important;
}}
[data-testid="stBottom"] .st-key-slic_portal_composer [data-testid="stChatInput"] > div {{
  position: relative !important;
  min-height: 0 !important;
  height: auto !important;
  padding-bottom: 2.6rem !important;
  border-radius: 1rem !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
}}
[data-testid="stBottom"] .st-key-slic_portal_composer [data-testid="stChatInput"] textarea {{
  background: transparent !important;
  min-height: 2.6rem !important;
  max-height: 14rem !important;
  overflow-y: auto !important;
  resize: none !important;
  width: 100% !important;
  max-width: none !important;
  padding-top: 0.6rem !important;
  padding-right: 0.9rem !important;
  padding-bottom: 0.25rem !important;
  color: var(--foreground) !important;
}}
/* Send arrow sits bottom-right of the card, level with the pills */
.st-key-slic_portal_composer [data-testid="stChatInput"] > div > div,
.st-key-slic_portal_composer [data-testid="stChatInput"] [data-baseweb="textarea"] {{
  position: static !important;
}}
/* Send button is pinned bottom-right, so the text can use the full card width */
.st-key-slic_portal_composer [data-testid="stChatInput"] [data-baseweb="textarea"],
.st-key-slic_portal_composer [data-testid="stChatInput"] [data-baseweb="textarea"] > div {{
  flex: 1 1 auto !important;
  width: 100% !important;
  max-width: none !important;
  margin-right: 0 !important;
  padding-right: 0 !important;
}}
.st-key-slic_portal_composer [data-testid="stChatInputSubmitButton"] {{
  position: absolute !important;
  right: 0.6rem !important;
  bottom: 0.5rem !important;
  top: auto !important;
  margin: 0 !important;
  z-index: 7 !important;
}}
/* Stop button takes the send spot while an answer is being looked up */
.st-key-slic_portal_stop {{
  position: absolute !important;
  right: 0.6rem !important;
  bottom: 0.5rem !important;
  width: auto !important;
  margin: 0 !important;
  z-index: 8 !important;
}}
.st-key-slic_portal_stop button {{
  width: 2rem !important;
  min-width: 2rem !important;
  height: 2rem !important;
  min-height: 2rem !important;
  padding: 0 !important;
  border-radius: 0.5rem !important;
  background: var(--primary) !important;
  border: none !important;
  color: var(--primary-foreground) !important;
}}
.st-key-slic_portal_stop button:hover {{
  background: var(--primary) !important;
  opacity: 0.9 !important;
}}
.st-key-slic_portal_stop button * {{
  color: var(--primary-foreground) !important;
  -webkit-text-fill-color: var(--primary-foreground) !important;
}}
.st-key-slic_portal_stop button p {{
  display: none !important;
}}
.st-key-slic_portal_composer:has(.st-key-slic_portal_stop) [data-testid="stChatInputSubmitButton"] {{
  visibility: hidden !important;
}}
.slic-thinking {{
  color: var(--muted-foreground);
  font-style: italic;
  animation: slic-thinking-pulse 1.4s ease-in-out infinite;
}}
@keyframes slic-thinking-pulse {{
  0%, 100% {{ opacity: 0.45; }}
  50% {{ opacity: 1; }}
}}
/* Pills live inside the composer card (absolute) so rail expand/collapse keeps them glued */
.st-key-slic_portal_composer .st-key-slic_portal_composer_pills,
.st-key-slic_portal_composer_pills {{
  position: absolute !important;
  left: 0.7rem !important;
  right: auto !important;
  bottom: 0.55rem !important;
  top: auto !important;
  z-index: 6 !important;
  display: flex !important;
  flex-direction: row !important;
  align-items: center !important;
  gap: 0.35rem !important;
  width: fit-content !important;
  max-width: calc(100% - 3.5rem) !important;
  height: auto !important;
  min-height: 0 !important;
  margin: 0 !important;
  padding: 0 !important;
  overflow: visible !important;
  background: transparent !important;
  pointer-events: auto !important;
  transform: none !important;
}}
.st-key-slic_portal_composer_pills > div,
.st-key-slic_portal_composer_pills [data-testid="stVerticalBlock"] {{
  display: flex !important;
  flex-direction: row !important;
  align-items: center !important;
  gap: 0.35rem !important;
  width: fit-content !important;
  height: auto !important;
  overflow: visible !important;
}}
.st-key-slic_portal_style_pill,
.st-key-slic_portal_mode_pill,
.st-key-slic_portal_composer_pills [data-testid="stPopover"],
.st-key-slic_portal_composer_pills [data-testid="stElementContainer"] {{
  width: fit-content !important;
  min-width: 0 !important;
  margin: 0 !important;
  padding: 0 !important;
  background: transparent !important;
  position: static !important;
}}
.st-key-slic_portal_style_pill [data-testid="stPopoverButton"],
.st-key-slic_portal_mode_pill [data-testid="stPopoverButton"],
.st-key-slic_portal_composer_pills [data-testid="stPopoverButton"] {{
  width: auto !important;
  min-height: 1.65rem !important;
  height: 1.65rem !important;
  border-radius: 0.45rem !important;
  padding: 0 0.5rem 0 0.6rem !important;
  background: transparent !important;
  border: 1px solid var(--border) !important;
  color: var(--foreground) !important;
  font-size: 0.78rem !important;
  font-weight: 550 !important;
  box-shadow: none !important;
}}
.st-key-slic_portal_style_pill [data-testid="stPopoverButton"]:hover,
.st-key-slic_portal_mode_pill [data-testid="stPopoverButton"]:hover,
.st-key-slic_portal_composer_pills [data-testid="stPopoverButton"]:hover {{
  background: var(--accent) !important;
  border-color: var(--border) !important;
}}
.st-key-slic_portal_style_pill [data-testid="stPopoverButton"] p,
.st-key-slic_portal_mode_pill [data-testid="stPopoverButton"] p,
.st-key-slic_portal_composer_pills [data-testid="stPopoverButton"] * {{
  color: var(--foreground) !important;
  -webkit-text-fill-color: var(--foreground) !important;
  font-size: 0.78rem !important;
  font-weight: 550 !important;
}}
/* Keep composer stacking open so menus can escape above the ask box */
[data-testid="stBottom"],
[data-testid="stBottom"] > div,
[data-testid="stBottomBlockContainer"],
.st-key-slic_portal_composer,
.st-key-slic_portal_composer_pills {{
  overflow: visible !important;
}}
/* Cursor-like mode menus */
[data-testid="stPopoverBody"] {{
  background: var(--popover) !important;
  background-color: var(--popover) !important;
  border: 1px solid var(--border) !important;
  border-radius: 0.55rem !important;
  box-shadow: 0 4px 6px -1px rgba(0,0,0,0.1), 0 2px 4px -2px rgba(0,0,0,0.1) !important;
  color: var(--foreground) !important;
  width: max-content !important;
  min-width: 10.5rem !important;
  max-width: 16rem !important;
  padding: 0.28rem !important;
  overflow: visible !important;
  opacity: 1 !important;
  visibility: visible !important;
  pointer-events: auto !important;
  z-index: 1000030 !important;
}}
[data-testid="stPopoverBody"] [data-testid="stVerticalBlock"],
[data-testid="stPopoverBody"] [data-testid="stElementContainer"],
[data-testid="stPopoverBody"] .stButton {{
  width: 100% !important;
  min-width: 0 !important;
  gap: 0.1rem !important;
  margin: 0 !important;
  padding: 0 !important;
}}
[data-testid="stPopoverBody"] .stButton button,
[data-testid="stPopoverBody"] button {{
  width: 100% !important;
  min-height: 1.7rem !important;
  height: auto !important;
  border: none !important;
  border-radius: 0.38rem !important;
  background: transparent !important;
  box-shadow: none !important;
  justify-content: flex-start !important;
  padding: 0.28rem 0.55rem !important;
  color: var(--popover-foreground) !important;
  -webkit-text-fill-color: var(--popover-foreground) !important;
  font-size: 0.8rem !important;
  font-weight: 500 !important;
}}
[data-testid="stPopoverBody"] button:hover {{
  background: var(--accent) !important;
  background-color: var(--accent) !important;
}}
[data-testid="stPopoverBody"] button[kind="secondary"],
[data-testid="stPopoverBody"] button[kind="primary"] {{
  background: var(--accent) !important;
  background-color: var(--accent) !important;
  color: var(--accent-foreground) !important;
  -webkit-text-fill-color: var(--accent-foreground) !important;
}}
[data-testid="stPopoverBody"] [data-testid="stMarkdownContainer"] p,
[data-testid="stPopoverBody"] button p {{
  color: inherit !important;
  -webkit-text-fill-color: inherit !important;
  font-size: 0.8rem !important;
  font-weight: 500 !important;
  text-align: left !important;
}}
[data-testid="stSidebar"] .st-key-portal_nav_rig_search [data-testid="stVerticalBlockBorderWrapper"],
[data-testid="stSidebar"] .st-key-portal_nav_rig_search [data-testid="stWidgetLabel"],
[data-testid="stSidebar"] .st-key-portal_nav_rig_search label {{
  margin: 0 !important; padding: 0 !important; min-height: 0 !important;
}}
[data-testid="stSidebar"] .st-key-portal_nav_rig_search [data-testid="stTextInput"] {{
  margin: 0 !important; padding: 0 !important;
  position: relative !important;
}}
/* Magnifying glass inside the expanded search field */
html:not(.slic-rail-collapsed) [data-testid="stSidebar"] .st-key-portal_nav_rig_search [data-testid="stTextInput"]::before {{
  content: "" !important;
  position: absolute !important;
  left: 0.7rem !important;
  top: 50% !important;
  transform: translateY(-50%) !important;
  width: 0.95rem !important;
  height: 0.95rem !important;
  z-index: 2 !important;
  pointer-events: none !important;
  background-color: var(--muted-foreground) !important;
  -webkit-mask-image: {_SEARCH_MASK} !important;
  mask-image: {_SEARCH_MASK} !important;
  -webkit-mask-size: contain !important;
  mask-size: contain !important;
  -webkit-mask-repeat: no-repeat !important;
  mask-repeat: no-repeat !important;
  -webkit-mask-position: center !important;
  mask-position: center !important;
}}
html:not(.slic-rail-collapsed) [data-testid="stSidebar"] .st-key-portal_nav_rig_search input {{
  padding-left: 2.05rem !important;
}}
.slic-brand {{
  font-family: Geist, Inter, sans-serif;
  font-weight: 700; font-size: 1.2rem; color: var(--sidebar-foreground) !important;
  margin: 0 !important; letter-spacing: 0.02em;
  line-height: 1 !important; white-space: nowrap;
}}
.slic-brand span {{ color: var(--slic-orange-light) !important; }}
.slic-nav-foot {{
  margin-top: 0.85rem; padding-top: 0.55rem;
  border-top: 1px solid var(--sidebar-border);
  font-size: 0.75rem; color: var(--muted-foreground) !important; line-height: 1.45;
}}
.slic-nav-nest {{
  margin: 0.1rem 0 0.1rem 0.35rem; padding-left: 0.45rem;
  border-left: 2px solid var(--sidebar-border);
}}
/* Compact clickable rig cards — whole tile is the hit target */
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] {{
  position: relative !important;
  border-radius: 6px !important;
  padding: 0 !important;
  margin: 0 0 0.28rem 0 !important;
  min-height: 2.55rem !important;
  overflow: hidden !important;
  cursor: pointer !important;
  background: var(--background) !important;
  box-shadow: none;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] > div {{
  gap: 0 !important;
}}
/* Small gap between rig cards (override Streamlit block spacing) */
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]:has([class*="st-key-slic_rail_rig_"]) {{
  gap: 0 !important;
}}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has([class*="st-key-slic_rail_rig_"]) {{
  margin: 0 !important;
  padding: 0 !important;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_online_"] {{
  border: 1px solid rgba(34, 197, 94, 0.65) !important;
  box-shadow:
    inset 0 0 0 1px rgba(34, 197, 94, 0.12),
    0 0 10px rgba(34, 197, 94, 0.07) !important;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_offline_"] {{
  border: 1px solid rgba(239, 68, 68, 0.62) !important;
  box-shadow:
    inset 0 0 0 1px rgba(239, 68, 68, 0.10),
    0 0 8px rgba(239, 68, 68, 0.05) !important;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"][class*="_cur_"] {{
  background: var(--sidebar-accent) !important;
}}
.slic-rail-rig-status {{
  display: flex !important; align-items: center !important; gap: 0.35rem !important;
  font-family: "Geist Mono", ui-monospace, monospace !important;
  font-size: 0.58rem !important; font-weight: 500 !important;
  letter-spacing: 0.12em !important; text-transform: uppercase !important;
  padding: 0.28rem 0.5rem 0 !important; line-height: 1 !important;
  user-select: none !important;
  pointer-events: none !important;
  position: relative !important;
  z-index: 2 !important;
}}
.slic-rail-rig-status.online {{ color: var(--ok-fg) !important; }}
.slic-rail-rig-status.offline {{ color: var(--bad-fg) !important; }}
.slic-rail-rig-dot {{
  width: 0.4rem; height: 0.4rem; border-radius: 999px;
  display: inline-block; flex: 0 0 auto;
  box-shadow: 0 0 8px currentColor;
}}
.slic-rail-rig-status.online .slic-rail-rig-dot {{
  background: var(--slic-ok); box-shadow: 0 0 8px rgba(34, 197, 94, 0.85);
}}
.slic-rail-rig-status.offline .slic-rail-rig-dot {{
  background: var(--slic-bad); box-shadow: 0 0 8px rgba(239, 68, 68, 0.75);
}}
/* Stretch the nav button across the whole card so the tile is clickable */
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] [class*="st-key-slic_nav_rig_"] {{
  position: absolute !important;
  inset: 0 !important;
  z-index: 1 !important;
  margin: 0 !important;
  padding: 0 !important;
  height: auto !important;
  min-height: 100% !important;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] [class*="st-key-slic_nav_rig_"] [data-testid="stVerticalBlockBorderWrapper"],
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] [class*="st-key-slic_nav_rig_"] > div {{
  height: 100% !important;
  margin: 0 !important;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] button:not([data-slic-rail-toggle]) {{
  position: absolute !important;
  inset: 0 !important;
  width: 100% !important;
  height: 100% !important;
  min-height: 100% !important;
  border-radius: 0 !important;
  padding: 1.05rem 0.5rem 0.28rem !important;
  margin: 0 !important;
  align-items: flex-end !important;
  background: transparent !important;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] button:not([data-slic-rail-toggle]):hover {{
  background: var(--sidebar-accent) !important;
}}
/* Oil derrick icon — green online / red offline */
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] button:not([data-slic-rail-toggle]) [data-testid="stIconMaterial"],
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] button:not([data-slic-rail-toggle]) [data-testid="stIcon"] {{
  color: transparent !important;
  -webkit-text-fill-color: transparent !important;
  font-size: 0 !important;
  line-height: 0 !important;
  width: 1.3rem !important;
  min-width: 1.3rem !important;
  height: 1.3rem !important;
  background-color: var(--sidebar-foreground) !important;
  -webkit-mask-image: {_DERRICK_MASK} !important;
  mask-image: {_DERRICK_MASK} !important;
  -webkit-mask-size: contain !important;
  mask-size: contain !important;
  -webkit-mask-repeat: no-repeat !important;
  mask-repeat: no-repeat !important;
  -webkit-mask-position: center !important;
  mask-position: center !important;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_online_"] button:not([data-slic-rail-toggle]) [data-testid="stIconMaterial"],
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_online_"] button:not([data-slic-rail-toggle]) [data-testid="stIcon"] {{
  background-color: {OK} !important;
  filter: drop-shadow(0 0 6px rgba(34, 197, 94, 0.65));
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_offline_"] button:not([data-slic-rail-toggle]) [data-testid="stIconMaterial"],
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_offline_"] button:not([data-slic-rail-toggle]) [data-testid="stIcon"] {{
  background-color: {BAD} !important;
  filter: drop-shadow(0 0 6px rgba(239, 68, 68, 0.55));
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] [data-testid="stElementContainer"]:has(.slic-rail-rig-status) {{
  margin: 0 !important; padding: 0 !important;
  min-height: 0 !important;
}}
[data-testid="stSidebar"] [data-testid="stTextInput"] input {{
  font-family: "Geist Mono", ui-monospace, monospace !important;
  font-size: 0.78rem !important;
  letter-spacing: 0.02em;
  background: transparent !important;
  border: 1px solid var(--input) !important;
  border-radius: calc(var(--radius) - 2px) !important;
  min-height: 2.1rem !important;
  height: 2.1rem !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .slic-brand,
html.slic-rail-collapsed .st-key-slic_portal_hard_reset,
html.slic-rail-collapsed .st-key-slic_portal_hard_reset *,
html.slic-rail-collapsed [data-testid="stColumn"]:has(.st-key-slic_portal_hard_reset),
html.slic-rail-collapsed [data-testid="stElementContainer"]:has(.st-key-slic_portal_hard_reset) {{
  display: none !important;
  width: 0 !important;
  min-width: 0 !important;
  flex: 0 0 0 !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .slic-nav-foot,
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.slic-nav-foot),
html.slic-rail-collapsed [data-testid="stSidebar"] .slic-nav-nest,
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stCaptionContainer"],
html.slic-rail-collapsed [data-testid="stSidebar"] .slic-rail-rig-status,
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.slic-rail-rig-status) {{
  display: none !important; height: 0 !important; margin: 0 !important;
  padding: 0 !important; overflow: hidden !important;
}}
/* Collapsed: force every rail row to center in the narrow strip */
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarUserContent"],
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > [data-testid="stVerticalBlock"],
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{
  align-items: center !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stElementContainer"] {{
  width: 100% !important;
  display: flex !important;
  justify-content: center !important;
  align-items: center !important;
}}
/* Collapsed search field → centered magnifying glass */
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search {{
  display: flex !important;
  justify-content: center !important;
  align-items: center !important;
  width: 100% !important;
  margin: 0.1rem 0 0.2rem !important;
  padding: 0 !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search [data-testid="stTextInput"],
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search [data-baseweb="input"],
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search [data-testid="stTextInputRootElement"],
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search [data-testid="stVerticalBlockBorderWrapper"] {{
  width: 2.35rem !important;
  max-width: 2.35rem !important;
  min-width: 2.35rem !important;
  margin: 0 auto !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  display: flex !important;
  justify-content: center !important;
  align-items: center !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search input {{
  width: 2.35rem !important;
  max-width: 2.35rem !important;
  height: 2.35rem !important;
  min-height: 2.35rem !important;
  padding: 0 !important;
  margin: 0 auto !important;
  border: none !important;
  border-radius: 0.55rem !important;
  color: transparent !important;
  -webkit-text-fill-color: transparent !important;
  caret-color: transparent !important;
  background-image: none !important;
  -webkit-mask-image: {_SEARCH_MASK} !important;
  mask-image: {_SEARCH_MASK} !important;
  -webkit-mask-size: 1.25rem !important;
  mask-size: 1.25rem !important;
  -webkit-mask-repeat: no-repeat !important;
  mask-repeat: no-repeat !important;
  -webkit-mask-position: center !important;
  mask-position: center !important;
  background-color: var(--sidebar-foreground) !important;
  cursor: pointer !important;
  box-shadow: none !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search input::placeholder {{
  color: transparent !important;
  opacity: 0 !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search input:hover {{
  background-color: var(--muted-foreground) !important;
}}
/* Selected rig: highlighted tile + accent bar, expanded and collapsed */
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"][class*="_cur_"] {{
  background: var(--sidebar-accent) !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"][class*="_cur_"] {{
  border: none !important;
  border-radius: calc(var(--radius) - 2px) !important;
  box-shadow: none !important;
  outline: none !important;
}}
html[data-slic-theme="dark"] [data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"][class*="_cur_"] {{
  background: rgba(255, 255, 255, 0.07) !important;
}}
[data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"][class*="_cur_"] button {{
  border-color: transparent !important;
  box-shadow: none !important;
  outline: none !important;
}}
/* Rig name label on hover — only needed when the rail is icons-only */
.slic-rail-tip {{
  position: fixed; z-index: 1000050; pointer-events: none;
  transform: translateY(-50%);
  display: none; align-items: center; gap: 0.4rem;
  padding: 0.3rem 0.55rem; border-radius: calc(var(--radius) - 2px);
  background: var(--popover); color: var(--popover-foreground);
  border: 1px solid var(--border);
  box-shadow: 0 4px 12px rgba(0,0,0,0.25);
  font-size: 0.78rem; font-weight: 500; white-space: nowrap;
}}
html.slic-rail-collapsed .slic-rail-tip.show {{ display: inline-flex; }}
.slic-rail-tip .dot {{ width: 0.45rem; height: 0.45rem; border-radius: 50%; background: var(--muted-foreground); }}
.slic-rail-tip .dot.online {{ background: {OK}; }}
.slic-rail-tip .dot.offline {{ background: {BAD}; }}
/* Collapsed rig tiles: drop card chrome, center derrick icons */
html.slic-rail-collapsed [data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] {{
  border: none !important; box-shadow: none !important;
  background: transparent !important;
  padding: 0 !important; margin: 0.1rem auto !important;
  width: 100% !important;
  min-height: 2.55rem !important;
  display: flex !important;
  justify-content: center !important;
  align-items: center !important;
  overflow: visible !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] [class*="st-key-slic_nav_rig_"] {{
  position: static !important;
  inset: auto !important;
  width: 100% !important;
  height: auto !important;
  min-height: 0 !important;
  display: flex !important;
  justify-content: center !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] button:not([data-slic-rail-toggle]) {{
  position: relative !important;
  inset: auto !important;
  width: 100% !important;
  height: 2.55rem !important;
  min-height: 2.55rem !important;
  padding: 0 !important;
  justify-content: center !important;
  align-items: center !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] button:not([data-slic-rail-toggle]) > div {{
  position: absolute !important;
  left: 50% !important;
  top: 50% !important;
  transform: translate(-50%, -50%) !important;
  justify-content: center !important;
  align-items: center !important;
  margin: 0 !important;
  width: auto !important;
  min-width: 0 !important;
  max-width: none !important;
  gap: 0 !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] button:not([data-slic-rail-toggle]) [data-testid="stIconMaterial"],
html.slic-rail-collapsed [data-testid="stSidebar"] [class*="st-key-slic_rail_rig_"] button:not([data-slic-rail-toggle]) [data-testid="stIcon"] {{
  margin: 0 !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search {{
  width: 100% !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-portal_nav_rig_search input {{
  display: block !important;
}}
/* Keep account / toggle row centered too */
html.slic-rail-collapsed [data-testid="stSidebar"] .slic-rail-head.slic-portal-brand-row {{
  width: 100% !important;
  justify-content: center !important;
}}
/* Collapsed brand row: drop logo/reset columns so the toggle sits dead-center */
html.slic-rail-collapsed .st-key-slic_portal_brand_row,
html.slic-rail-collapsed .st-key-slic_portal_brand_row [data-testid="stHorizontalBlock"] {{
  width: 100% !important;
  display: flex !important;
  justify-content: center !important;
  align-items: center !important;
  gap: 0 !important;
}}
html.slic-rail-collapsed .st-key-slic_portal_brand_row [data-testid="stColumn"]:not(:has([data-slic-rail-toggle])) {{
  display: none !important;
  width: 0 !important;
  min-width: 0 !important;
  flex: 0 0 0 !important;
}}
html.slic-rail-collapsed .st-key-slic_portal_brand_row [data-testid="stColumn"]:has([data-slic-rail-toggle]) {{
  flex: 0 0 auto !important;
  width: auto !important;
  min-width: 0 !important;
  margin: 0 auto !important;
  display: flex !important;
  justify-content: center !important;
}}
html.slic-rail-collapsed .st-key-slic_portal_brand_row [data-testid="stColumn"]:has([data-slic-rail-toggle]) * {{
  justify-content: center !important;
  margin-left: auto !important;
  margin-right: auto !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-slic_rail_foot,
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-slic_rail_account_btn {{
  width: 100% !important;
  display: flex !important;
  justify-content: center !important;
  align-items: center !important;
}}
/* Cards: dark panels + light text (beats global markdown color wars) */
[data-testid="stMain"] .slic-tile,
[data-testid="stMain"] .slic-card,
[data-testid="stMain"] .slic-rig-card,
[data-testid="stMain"] .slic-plc-card,
.slic-tile, .slic-card, .slic-rig-card, .slic-plc-card {{
  background: var(--card) !important; border: 1px solid var(--border) !important;
  border-radius: var(--radius); padding: 1rem 1.15rem;
  color: var(--foreground) !important; -webkit-text-fill-color: var(--foreground) !important;
}}
/* Rigs page tiles: whole card is the click target, tinted by status */
[class*="st-key-slic_rig_tile_"] .slic-rig-card {{
  pointer-events: none;
}}
[class*="st-key-slic_rig_tile_"] {{
  position: relative !important;
  gap: 0 !important;
  margin-bottom: 0.75rem !important;
  border-radius: 12px !important;
  transition: box-shadow 0.12s ease !important;
}}
html[data-slic-theme] [data-testid="stMain"] .slic-rig-card.slic-rig-card-online,
[data-testid="stMain"] .slic-rig-card.slic-rig-card-online,
.slic-rig-card.slic-rig-card-online {{
  background: linear-gradient(180deg, rgba(34,197,94,0.16), rgba(34,197,94,0.04)), var(--card) !important;
  border: 1px solid rgba(34,197,94,0.7) !important;
  box-shadow: inset 3px 0 0 {OK} !important;
}}
html[data-slic-theme] [data-testid="stMain"] .slic-rig-card.slic-rig-card-offline,
[data-testid="stMain"] .slic-rig-card.slic-rig-card-offline,
.slic-rig-card.slic-rig-card-offline {{
  background: linear-gradient(180deg, rgba(239,68,68,0.16), rgba(239,68,68,0.04)), var(--card) !important;
  border: 1px solid rgba(239,68,68,0.7) !important;
  box-shadow: inset 3px 0 0 {BAD} !important;
}}
[class*="st-key-slic_rig_tile_online_"]:hover .slic-rig-card {{
  border-color: {OK} !important;
  box-shadow: inset 3px 0 0 {OK}, 0 6px 18px rgba(34,197,94,0.18) !important;
}}
[class*="st-key-slic_rig_tile_offline_"]:hover .slic-rig-card {{
  border-color: {BAD} !important;
  box-shadow: inset 3px 0 0 {BAD}, 0 6px 18px rgba(239,68,68,0.18) !important;
}}
/* Invisible button stretched over the card */
/* Wrappers between the overlay host and the button must not be positioned, or the
   absolute button sizes to them instead of the whole card. */
[class*="st-key-slic_rig_tile_"] [class*="st-key-open_rig_"] div {{
  position: static !important;
  width: auto !important;
  height: auto !important;
}}
[class*="st-key-slic_rig_tile_"] [class*="st-key-open_rig_"] {{
  position: absolute !important;
  inset: 0 !important;
  width: auto !important;
  height: auto !important;
  z-index: 5 !important;
  margin: 0 !important;
  padding: 0 !important;
}}
[class*="st-key-slic_rig_tile_"] [class*="st-key-open_rig_"] button {{
  position: absolute !important;
  inset: 0 !important;
  width: 100% !important;
  height: 100% !important;
  min-height: 100% !important;
  margin: 0 !important;
  padding: 0 !important;
  border: none !important;
  border-radius: 12px !important;
  background: transparent !important;
  color: transparent !important;
  cursor: pointer !important;
}}
[class*="st-key-slic_rig_tile_"] [class*="st-key-open_rig_"] button * {{
  opacity: 0 !important;
}}
[data-testid="stMain"] .slic-tile *,
[data-testid="stMain"] .slic-card *,
[data-testid="stMain"] .slic-rig-card *,
[data-testid="stMain"] .slic-plc-card *,
.slic-tile *, .slic-card *, .slic-rig-card *, .slic-plc-card * {{
  color: var(--foreground) !important; -webkit-text-fill-color: var(--foreground) !important;
}}
[data-testid="stMain"] .slic-tile .label,
[data-testid="stMain"] .slic-card .label,
.slic-tile .label, .slic-card .label {{
  font-size: 0.82rem; color: var(--muted-foreground) !important; -webkit-text-fill-color: var(--muted-foreground) !important;
}}
[data-testid="stMain"] .slic-tile .value, .slic-tile .value {{
  font-family: Geist, Inter, sans-serif;
  font-size: 1.75rem; font-weight: 700; margin-top: 0.25rem;
  color: var(--card-foreground) !important; -webkit-text-fill-color: var(--card-foreground) !important;
}}
[data-testid="stMain"] .slic-tile .sub, .slic-tile .sub {{
  font-size: 0.75rem; margin-top: 0.15rem;
  color: var(--muted-foreground) !important; -webkit-text-fill-color: var(--muted-foreground) !important;
}}
.slic-crumb {{
  font-size: 0.82rem; margin-bottom: 0.25rem;
  color: var(--muted-foreground) !important; -webkit-text-fill-color: var(--muted-foreground) !important;
}}
.slic-h1 {{
  font-family: Geist, Inter, sans-serif;
  font-size: 1.7rem; font-weight: 700; margin: 0 0 0.35rem;
  color: var(--foreground) !important; -webkit-text-fill-color: var(--foreground) !important;
}}
.slic-plc-bar {{
  display: flex; flex-wrap: wrap; align-items: center; gap: 0.15rem 0.45rem;
  font-size: 0.8rem; line-height: 1.2;
  padding: 0.3rem 0.65rem; margin: 0 0 0.6rem;
  border: 1px solid var(--border); border-radius: calc(var(--radius) - 2px); background: var(--card);
  color: var(--muted-foreground) !important; -webkit-text-fill-color: var(--muted-foreground) !important;
}}
.slic-plc-bar b {{ color: var(--foreground) !important; -webkit-text-fill-color: var(--foreground) !important; }}
.slic-plc-bar .sep {{ opacity: 0.5; }}
.slic-plc-bar .dot {{ width: 0.5rem; height: 0.5rem; border-radius: 50%; display: inline-block; margin-right: 0.3rem; }}
.slic-plc-bar .dot.online {{ background: #3FB950; }}
.slic-plc-bar .dot.offline {{ background: #E5534B; }}
.slic-plc-bar .dot.unknown {{ background: var(--muted-foreground); }}
.slic-plc-bar .lights {{ display: inline-flex; gap: 0.7rem; }}
.slic-plc-bar .light {{ display: inline-flex; align-items: center; }}
.st-key-slic_rig_tabs .slic-plc-bar {{
  margin: 0; padding: 0 0.15rem; border: none; background: transparent;
  font-size: 0.76rem; gap: 0.1rem 0.55rem;
}}
.slic-plc-bar {{ min-width: 0; max-width: 100%; box-sizing: border-box; }}
.slic-plc-bar .part {{
  display: inline-flex; align-items: center; min-width: 0;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  line-height: 1.45;
}}
.slic-plc-bar .part:last-child {{ flex: 1 1 0; display: block; }}
/* shadcn-style native widgets, independent of Streamlit's own light/dark state */
[data-testid="stMain"] [data-testid="stBaseButton-secondary"],
[data-testid="stMain"] [data-testid="stBaseButton-secondaryFormSubmit"],
[data-testid="stMain"] [data-testid="stDownloadButton"] button,
[data-testid="stMain"] [data-testid="stPopoverButton"] {{
  background: var(--background) !important;
  border: 1px solid var(--input) !important;
  color: var(--foreground) !important;
  border-radius: calc(var(--radius) - 2px) !important;
  box-shadow: 0 1px 2px rgba(0,0,0,0.05) !important;
}}
[data-testid="stMain"] [data-testid="stBaseButton-secondary"]:hover,
[data-testid="stMain"] [data-testid="stBaseButton-secondaryFormSubmit"]:hover,
[data-testid="stMain"] [data-testid="stDownloadButton"] button:hover,
[data-testid="stMain"] [data-testid="stPopoverButton"]:hover {{
  background: var(--accent) !important;
  border-color: var(--input) !important;
}}
[data-testid="stMain"] [data-testid="stBaseButton-primary"],
[data-testid="stMain"] [data-testid="stBaseButton-primaryFormSubmit"] {{
  background: var(--primary) !important;
  border: 1px solid var(--primary) !important;
  color: var(--primary-foreground) !important;
  border-radius: calc(var(--radius) - 2px) !important;
}}
[data-testid="stMain"] [data-testid="stBaseButton-primary"]:hover,
[data-testid="stMain"] [data-testid="stBaseButton-primaryFormSubmit"]:hover {{
  opacity: 0.9 !important;
}}
[data-testid="stMain"] [data-testid="stBaseButton-tertiary"] {{
  color: var(--foreground) !important;
}}
[data-testid="stMain"] [data-testid^="stBaseButton-"] p,
[data-testid="stMain"] [data-testid="stDownloadButton"] button p,
[data-testid="stMain"] [data-testid="stPopoverButton"] p {{
  color: inherit !important;
  -webkit-text-fill-color: currentColor !important;
}}
[data-testid="stMain"] [data-testid="stExpander"] details {{
  background: var(--card) !important;
  border: 1px solid var(--border) !important;
  border-radius: var(--radius) !important;
}}
[data-testid="stMain"] [data-testid="stExpander"] summary,
[data-testid="stMain"] [data-testid="stExpander"] summary * {{
  color: var(--foreground) !important;
  -webkit-text-fill-color: var(--foreground) !important;
}}
[data-testid="stMain"] [data-testid="stExpander"] summary:hover {{
  background: var(--accent) !important;
}}
[data-testid="stMain"] [data-testid="stTextInputRootElement"],
[data-testid="stMain"] [data-baseweb="input"],
[data-testid="stMain"] [data-baseweb="textarea"],
[data-testid="stMain"] [data-baseweb="select"] > div {{
  background: transparent !important;
  border-color: var(--input) !important;
}}
[data-testid="stMain"] [data-baseweb="input"] input,
[data-testid="stMain"] [data-baseweb="textarea"] textarea,
[data-testid="stMain"] [data-baseweb="select"] * {{
  color: var(--foreground) !important;
  -webkit-text-fill-color: var(--foreground) !important;
  background: transparent !important;
}}
[data-testid="stMain"] [data-testid="stFileUploaderDropzone"] {{
  background: var(--card) !important;
  border: 1px dashed var(--input) !important;
  color: var(--muted-foreground) !important;
}}
[data-testid="stMain"] [data-testid="stForm"],
[data-testid="stMain"] [data-testid="stVerticalBlockBorderWrapper"][data-test-border="true"] {{
  border-color: var(--border) !important;
  border-radius: var(--radius) !important;
}}
/* Segmented controls = shadcn Tabs: muted track, active pill on background */
[data-testid="stMain"] [data-testid="stButtonGroup"] [role="radiogroup"] {{
  background: var(--muted) !important;
  border-radius: var(--radius) !important;
  padding: 3px !important;
  gap: 3px !important;
}}
[data-testid="stMain"] button[data-variant="segmented_control"],
[data-testid="stMain"] button[data-variant="segmented_control"][aria-checked="true"] {{
  border: none !important;
  border-radius: calc(var(--radius) - 3px) !important;
  box-shadow: none !important;
}}
[data-testid="stMain"] button[data-variant="segmented_control"] {{
  background: transparent !important;
  color: var(--muted-foreground) !important;
}}
[data-testid="stMain"] button[data-variant="segmented_control"]:hover {{
  color: var(--foreground) !important;
}}
[data-testid="stMain"] button[data-variant="segmented_control"][aria-checked="true"] {{
  background: var(--background) !important;
  color: var(--foreground) !important;
  box-shadow: 0 1px 2px rgba(0,0,0,0.25) !important;
}}
html[data-slic-theme="dark"] [data-testid="stMain"] button[data-variant="segmented_control"][aria-checked="true"] {{
  background: var(--input) !important;
}}
[data-testid="stMain"] button[data-variant="segmented_control"] p,
[data-testid="stMain"] button[data-variant="segmented_control"] div {{
  color: inherit !important;
  -webkit-text-fill-color: currentColor !important;
}}
/* Native tabs: always readable whatever theme Streamlit itself thinks it is in */
[data-testid="stTabs"] [data-testid="stTab"],
[data-testid="stTabs"] [data-testid="stTab"] *,
[data-testid="stTabs"] [role="tab"],
[data-testid="stTabs"] [role="tab"] * {{
  color: var(--muted-foreground) !important;
  -webkit-text-fill-color: var(--muted-foreground) !important;
  opacity: 1 !important;
}}
[data-testid="stTabs"] [data-testid="stTab"][aria-selected="true"],
[data-testid="stTabs"] [data-testid="stTab"][aria-selected="true"] *,
[data-testid="stTabs"] [role="tab"][aria-selected="true"],
[data-testid="stTabs"] [role="tab"][aria-selected="true"] * {{
  color: var(--foreground) !important;
  -webkit-text-fill-color: var(--foreground) !important;
}}
[data-testid="stTabs"] [data-baseweb="tab-highlight"] {{ background: var(--foreground) !important; }}
[data-testid="stTabs"] [data-baseweb="tab-border"] {{ background: var(--border) !important; }}
/* Status strip hangs off the bottom of the tabs as one attached unit */
.st-key-slic_rig_tabs,
.st-key-slic_rig_tabs > div,
.st-key-slic_rig_tabs [data-testid="stVerticalBlock"],
.st-key-slic_rig_tabs [data-testid="stElementContainer"],
.st-key-slic_rig_tabs [data-testid="stMarkdown"],
.st-key-slic_rig_tabs [data-testid="stMarkdownContainer"] {{
  height: auto !important;
  max-height: none !important;
  overflow: visible !important;
}}
.st-key-slic_rig_tabs,
.st-key-slic_rig_tabs > div,
.st-key-slic_rig_tabs [data-testid="stVerticalBlock"] {{
  gap: 0 !important;
}}
.st-key-slic_rig_tabs [data-testid="stButtonGroup"] button:first-child {{
  border-bottom-left-radius: 0 !important;
}}
.st-key-slic_rig_tabs [data-testid="stButtonGroup"] button:last-child {{
  border-bottom-right-radius: 0 !important;
}}
.st-key-slic_rig_tabs .slic-plc-bar {{
  margin: 0 !important;
  padding: 0.3rem 0.75rem !important;
  min-height: 1.7rem;
  border: 1px solid var(--border) !important;
  border-top: none !important;
  border-radius: 0 0 var(--radius) var(--radius) !important;
  background: var(--card) !important;
}}
html:has(.st-key-slic_doc_panel):not(.slic-doc-closing) [data-testid="stLayoutWrapper"]:has(> .st-key-slic_rig_tabs) {{
  margin-right: calc(min(46vw, 56rem) + 1rem) !important;
  width: auto !important;
  max-width: calc(100% - min(46vw, 56rem) - 1rem) !important;
}}
html:has(.st-key-slic_doc_panel) [data-testid="stLayoutWrapper"] > .st-key-slic_rig_tabs {{
  margin-right: 0 !important;
}}
.st-key-slic_rig_tabs .slic-plc-bar .lights {{
  gap: 0.55rem; padding: 0 0.55rem;
  border-left: 1px solid var(--border);
  border-right: 1px solid var(--border);
}}
.slic-sub, .slic-sub b {{
  color: var(--muted-foreground) !important; -webkit-text-fill-color: var(--muted-foreground) !important;
  margin-bottom: 1rem;
}}
[data-testid="stMain"] h4 {{
  color: var(--foreground) !important; -webkit-text-fill-color: var(--foreground) !important;
}}
.slic-badge {{
  display: inline-block; font-size: 0.72rem; font-weight: 600;
  padding: 0.2rem 0.55rem; border-radius: 999px;
}}
.slic-badge.online {{ background: var(--ok-bg) !important; color: var(--ok-fg) !important; -webkit-text-fill-color: var(--ok-fg) !important; }}
.slic-badge.offline {{ background: var(--secondary) !important; color: var(--secondary-foreground) !important; -webkit-text-fill-color: var(--secondary-foreground) !important; }}
.slic-badge.alarm {{ background: var(--warn-bg) !important; color: var(--warn-fg) !important; -webkit-text-fill-color: var(--warn-fg) !important; }}
.slic-badge.stub {{ background: var(--secondary) !important; color: var(--muted-foreground) !important; -webkit-text-fill-color: var(--muted-foreground) !important; }}
/* Rig cards already show status by color — badge is plain text, no pill/circle */
html .slic-rig-card span.slic-badge.online,
html .slic-rig-card span.slic-badge.offline,
html .slic-rig-card span.slic-badge.alarm {{
  background: transparent !important;
  padding: 0 !important;
  border-radius: 0 !important;
  height: auto !important;
  align-self: flex-start !important;
  font-size: 0.8rem !important;
}}
html .slic-rig-card span.slic-badge.online {{ color: var(--ok-fg) !important; -webkit-text-fill-color: var(--ok-fg) !important; }}
html .slic-rig-card span.slic-badge.offline {{ color: var(--bad-fg) !important; -webkit-text-fill-color: var(--bad-fg) !important; }}
.slic-chip {{
  display: inline-block; border-radius: 6px; padding: 4px 8px;
  font-size: 12px; font-weight: 600; margin: 2px;
}}
.slic-chip.ok {{ background: var(--ok-bg) !important; color: var(--ok-fg) !important; -webkit-text-fill-color: var(--ok-fg) !important; }}
.slic-chip.off {{ background: var(--secondary) !important; color: var(--secondary-foreground) !important; -webkit-text-fill-color: var(--secondary-foreground) !important; }}
.slic-mono {{ font-family: "Geist Mono", ui-monospace, monospace; font-size: 0.85rem; }}
.slic-placeholder {{
  border: 1px dashed var(--border); border-radius: 10px; padding: 1rem;
  color: var(--muted-foreground) !important; -webkit-text-fill-color: var(--muted-foreground) !important; background: var(--muted) !important;
}}
.slic-readonly {{
  background: var(--ok-bg) !important; color: var(--ok-fg) !important; -webkit-text-fill-color: var(--ok-fg) !important;
  border-radius: 999px; padding: 6px 12px; font-size: 13px; font-weight: 600; display: inline-block;
}}
section[data-testid="stSidebar"] .st-key-portal_nav_search input {{
  background: transparent !important;
  color: var(--sidebar-foreground) !important; -webkit-text-fill-color: var(--sidebar-foreground) !important;
  border-color: var(--input) !important;
}}
section[data-testid="stSidebar"] .st-key-portal_nav_search input::placeholder {{
  color: var(--muted-foreground) !important; -webkit-text-fill-color: var(--muted-foreground) !important;
}}
</style>
"""


def inject_portal_css() -> None:
    st.markdown(PORTAL_CSS, unsafe_allow_html=True)


def _esc(s: object) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def _active_pack(row: dict | None = None) -> str:
    """Equipment pack name (same default as app.PACK). Not on slicbot.config."""
    for src in (row or {},):
        for key in ("pack", "pack_name", "machine"):
            val = (src.get(key) or "").strip()
            if val:
                return val
    return "TPC"


def badge_html(status: str) -> str:
    s = (status or "Offline").strip()
    cls = "online" if s == "Online" else "alarm" if s == "Alarm" else "offline"
    return f'<span class="slic-badge {cls}">{_esc(s)}</span>'


def scope_key(scope: str | None) -> str:
    sc, _ = logdb.normalize_scope(scope)
    return sc or "rig"


def open_portal_screen(
    screen: str,
    *,
    rig: str | None = None,
    plc_id: str | None = None,
    tab: str | None = None,
    scope: str | None = None,
) -> None:
    st.session_state.screen = screen
    if rig is not None:
        st.session_state.portal_rig_id = rig
    if plc_id is not None:
        st.session_state.portal_plc_id = plc_id
    if tab is not None:
        st.session_state.portal_rig_tab = tab
    if scope is not None:
        st.session_state.portal_chat_scope = scope_key(scope)
    try:
        q: dict = {"s": screen}
        if rig:
            q["rig"] = rig
        if plc_id:
            q["plc"] = plc_id
        if tab:
            q["tab"] = tab
        if scope:
            q["scope"] = scope_key(scope)
        st.query_params.from_dict(q)
    except Exception:
        pass
    st.rerun()


def sync_portal_query_params() -> None:
    if st.session_state.get("_portal_qp_synced"):
        return
    st.session_state._portal_qp_synced = True
    try:
        qp = st.query_params
    except Exception:
        return
    s = (qp.get("s") or "").strip()
    if s in ("fleet", "rig", "plc", "log", "add_rig", "settings", "database", "pumps"):
        st.session_state.screen = s
    rig = (qp.get("rig") or "").strip()
    if rig:
        st.session_state.portal_rig_id = rig
    plc_id = (qp.get("plc") or "").strip()
    if plc_id:
        st.session_state.portal_plc_id = plc_id
    tab = (qp.get("tab") or "").strip().lower()
    if tab in ("overview", "chat", "kb", "status", "bot", "knowledge", "plc"):
        if tab in ("status", "plc"):
            tab = "overview"
        elif tab == "bot":
            tab = "chat"
        elif tab == "knowledge":
            tab = "kb"
        st.session_state.portal_rig_tab = tab
    scope = (qp.get("scope") or "").strip()
    if scope:
        st.session_state.portal_chat_scope = scope_key(scope)


def render_portal_brand(*, show_hard_reset: bool = False) -> None:
    """Brand mark, optional hard-reset, and rail collapse on one row."""
    with st.container(key="slic_portal_brand_row"):
        brand_c, reset_c, toggle_c = st.columns(
            [5.6, 1.1, 1.1] if show_hard_reset else [6.7, 0.01, 1.2],
            gap="small",
            vertical_alignment="center",
        )
        with brand_c:
            with st.container(key="slic_portal_brand_link"):
                st.markdown(
                    '<div class="slic-brand">SLIC<span>Portal</span></div>',
                    unsafe_allow_html=True,
                )
                if st.button("Rigs", key="slic_portal_brand_home", type="tertiary"):
                    open_portal_screen("fleet")
        with reset_c:
            if show_hard_reset:
                if st.button(
                    "",
                    icon=":material/restart_alt:",
                    type="tertiary",
                    key="slic_portal_hard_reset",
                    help="Hard reset: reload code, clear caches, drop PLC session, redraw.",
                ):
                    st.session_state.hard_reset = True
                    st.rerun(scope="app")
        with toggle_c:
            st.html(
                """
                <button type="button" data-slic-rail-toggle title="Close sidebar" aria-label="Close sidebar">
                  <span class="slic-rail-panel-icon" aria-hidden="true"></span>
                </button>
                """
            )


def render_portal_rail_header() -> None:
    """Sticky left-rail header: logo, hard reset, collapse, and search."""
    inject_portal_css()
    with st.container(key="slic_portal_rail_header"):
        render_portal_brand(show_hard_reset=True)
        st.text_input(
            "Search rigs",
            placeholder="Search rigs…",
            label_visibility="collapsed",
            key="portal_nav_rig_search",
    )


def render_portal_nav_foot() -> None:
    st.markdown(
        '<div class="slic-nav-foot">Read-only. SLICBOT never writes to a PLC or device.</div>',
        unsafe_allow_html=True,
    )


def _rail_key_part(value: str) -> str:
    """Safe fragment for Streamlit widget / container keys."""
    part = re.sub(r"[^a-zA-Z0-9]+", "_", (value or "").strip())
    return part.strip("_") or "x"


def group_by_rig(status_rows: list[dict] | None = None) -> list[dict]:
    rows = status_rows if status_rows is not None else fleet.check_all()
    by_rig: dict[str, list[dict]] = {}
    for r in rows:
        rid = (r.get("rig_id") or "UNKNOWN").strip() or "UNKNOWN"
        by_rig.setdefault(rid, []).append(r)
    for rid in fleet.load_empty_rigs():
        by_rig.setdefault(rid, [])
    cards = []
    for rid, plcs in sorted(by_rig.items(), key=lambda x: x[0].lower()):
        online_n = sum(1 for p in plcs if p.get("online"))
        cards.append({
            "id": rid,
            "name": rid,
            "site": (plcs[0].get("notes") or "").split(".")[0] if plcs else "—",
            "status": "Online" if online_n else "Offline",
            "plcs": plcs,
            "plc_online": online_n,
            "plc_total": len(plcs),
            "collector": "No link",
            "upload": "—",
        })
    return cards


def rigs_summary(cards: list[dict], plc_rows: list[dict]) -> dict:
    n_rigs = len(cards)
    n_on = sum(1 for c in cards if c.get("status") == "Online")
    try:
        q_today = logdb.count_questions_today()
    except Exception:
        q_today = 0
    return {
        "rigs_online": n_on,
        "rigs_total": n_rigs,
        "plcs_online": sum(1 for p in plc_rows if p.get("online")),
        "plcs_total": len(plc_rows),
        "questions_today": q_today,
    }


def plcs_for_rig(rig_id: str, status_rows: list[dict] | None = None) -> list[dict]:
    rid = (rig_id or "").strip()
    rows = status_rows if status_rows is not None else fleet.load()
    return [p for p in rows if (p.get("rig_id") or "") == rid]


def get_plc(plc_id: str) -> dict | None:
    pid = (plc_id or "").strip()
    for p in fleet.load():
        if p.get("id") == pid:
            return p
    return None


def _plc_short_name(p: dict, rig_id: str) -> str:
    """Rail label without repeating the rig id prefix."""
    name = (p.get("name") or p.get("id") or "PLC").strip()
    rid = (rig_id or "").strip()
    for sep in (" · ", " - ", " — ", ": "):
        prefix = f"{rid}{sep}"
        if rid and name.startswith(prefix):
            return name[len(prefix):].strip() or name
    return name


def _pick_answer_style(style: str, pop_key: str) -> None:
    st.session_state.portal_answer_style = style
    st.session_state.portal_ask_role = (
        "Technician" if style in ("Technician", "Electrician") else "Driller"
    )
    st.session_state[pop_key] = False


def _pick_reply_mode(mode: str, pop_key: str) -> None:
    st.session_state.chat_response_mode = ai.normalize_response_mode(mode)
    st.session_state[pop_key] = False


_CHAT_TEXT_SIZES = {"Small": 0.85, "Medium": 1.0, "Large": 1.15, "Extra large": 1.3}


def _pick_text_size(size: str, pop_key: str) -> None:
    st.session_state.portal_text_size = size
    st.session_state[pop_key] = False


def _show_portal_composer_pills(*, rid: str) -> None:
    """Cursor-style pills: Answer style + Reply mode (faster labeled)."""
    style_opts = ["Technician", "Electrician", "Driller"]
    style = st.session_state.get("portal_answer_style") or "Technician"
    if style not in style_opts:
        style = "Technician"
    mode = ai.normalize_response_mode(st.session_state.get("chat_response_mode"))
    mode_labels = (
        ("Non-responsive · faster", "non_responsive"),
        ("Responsive", "responsive"),
    )
    mode_label = next(name for name, key in mode_labels if key == mode)
    size = st.session_state.get("portal_text_size") or "Medium"
    if size not in _CHAT_TEXT_SIZES:
        size = "Medium"

    with st.container(key="slic_portal_composer_pills"):
        # No on_change="rerun" — that remounts/closes the menu as soon as it opens.
        with st.popover(
            style,
            type="tertiary",
            width="content",
            key="slic_portal_style_pill",
        ):
            for opt in style_opts:
                st.button(
                    opt,
                    key=f"slic_portal_style_{rid}_{opt}",
                    type="secondary" if opt == style else "tertiary",
                    width="stretch",
                    on_click=_pick_answer_style,
                    args=(opt, "slic_portal_style_pill"),
                )
        with st.popover(
            mode_label,
            type="tertiary",
            width="content",
            key="slic_portal_mode_pill",
        ):
            for name, key in mode_labels:
                st.button(
                    name,
                    key=f"slic_portal_mode_{rid}_{key}",
                    type="secondary" if key == mode else "tertiary",
                    width="stretch",
                    on_click=_pick_reply_mode,
                    args=(key, "slic_portal_mode_pill"),
                )
        with st.popover(
            f"Text · {size}",
            type="tertiary",
            width="content",
            key="slic_portal_size_pill",
        ):
            for name in _CHAT_TEXT_SIZES:
                st.button(
                    name,
                    key=f"slic_portal_size_{rid}_{name}",
                    type="secondary" if name == size else "tertiary",
                    width="stretch",
                    on_click=_pick_text_size,
                    args=(name, "slic_portal_size_pill"),
                )
    rem = _CHAT_TEXT_SIZES[size]
    st.html(
        f"""<style>
        .st-key-slic_portal_chat_pane [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] p,
        .st-key-slic_portal_chat_pane [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] li,
        .st-key-slic_portal_chat_pane [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] td,
        .st-key-slic_portal_chat_pane [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] th,
        [data-testid="stBottom"] [data-testid="stChatInputTextArea"] {{
          font-size: {rem}rem !important;
        }}
        </style>"""
    )
    st.session_state.portal_ask_role = (
        "Technician" if style in ("Technician", "Electrician") else "Driller"
    )


def _mount_portal_composer_pills() -> None:
    """Keep pills absolute inside the composer card; pin open menus above the pills."""
    st.html(
        """
        <script>
        (() => {
          const isVisible = (el) => {
            if (!el) return false;
            const s = window.getComputedStyle(el);
            if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;
            const r = el.getBoundingClientRect();
            return r.width > 2 && r.height > 2;
          };
          const gluePillsToCard = () => {
            const card = document.querySelector('.st-key-slic_portal_composer');
            const pills = document.querySelector('.st-key-slic_portal_composer_pills');
            if (!card || !pills) return false;
            // Absolute inside the card = one unit (survives left-rail expand/collapse).
            pills.style.setProperty('position', 'absolute', 'important');
            pills.style.setProperty('left', '0.7rem', 'important');
            pills.style.setProperty('right', 'auto', 'important');
            pills.style.setProperty('bottom', '0.55rem', 'important');
            pills.style.setProperty('top', 'auto', 'important');
            pills.style.setProperty('transform', 'none', 'important');
            pills.style.setProperty('margin', '0', 'important');
            pills.style.setProperty('z-index', '6', 'important');
            card.style.setProperty('position', 'relative', 'important');
            card.style.setProperty('overflow', 'visible', 'important');

            // Absolute pills make Streamlit open menus at the old in-flow spot —
            // re-anchor any visible menu above the matching pill.
            const triggers = Array.from(pills.querySelectorAll('[data-testid="stPopoverButton"]'));
            const bodies = Array.from(document.querySelectorAll('[data-testid="stPopoverBody"]'))
              .filter(isVisible);
            bodies.forEach((body) => {
              const t = (body.innerText || '').toLowerCase();
              let trigger = null;
              if (t.includes('technician') || t.includes('driller') || t.includes('electrician')) {
                trigger = triggers[0] || null;
              } else if (t.includes('responsive')) {
                trigger = triggers[1] || triggers[0] || null;
              } else {
                trigger = triggers.find((btn) => btn.getAttribute('aria-expanded') === 'true')
                  || triggers[triggers.length - 1]
                  || null;
              }
              if (!trigger) return;
              const tr = trigger.getBoundingClientRect();
              if (!tr.width) return;
              const gap = 8;
              body.style.setProperty('position', 'fixed', 'important');
              body.style.setProperty('left', Math.max(8, tr.left) + 'px', 'important');
              body.style.setProperty('right', 'auto', 'important');
              body.style.setProperty('bottom', 'auto', 'important');
              // Place above the pill; fall back slightly lower if near the top edge.
              const approxH = Math.max(body.getBoundingClientRect().height || 0, 72);
              let top = tr.top - approxH - gap;
              if (top < 8) top = Math.min(window.innerHeight - approxH - 8, tr.bottom + gap);
              body.style.setProperty('top', Math.max(8, top) + 'px', 'important');
              body.style.setProperty('transform', 'none', 'important');
              body.style.setProperty('z-index', '1000030', 'important');
              body.style.setProperty('min-width', Math.max(168, tr.width) + 'px', 'important');
              body.style.setProperty('opacity', '1', 'important');
              body.style.setProperty('visibility', 'visible', 'important');
              body.style.setProperty('pointer-events', 'auto', 'important');
              body.style.setProperty('display', 'block', 'important');
            });
            return true;
          };
          const burstGlue = () => {
            gluePillsToCard();
            [16, 48, 100, 180, 320, 500].forEach((ms) => setTimeout(gluePillsToCard, ms));
          };
          const scheduleGlue = () => {
            clearTimeout(window.__slicPortalComposerTimer);
            window.__slicPortalComposerTimer = setTimeout(gluePillsToCard, 30);
          };
          gluePillsToCard();
          setTimeout(gluePillsToCard, 120);
          if (!window.__slicPortalComposerBound) {
            window.__slicPortalComposerBound = true;
            window.addEventListener('resize', scheduleGlue);
            document.addEventListener('scroll', scheduleGlue, { passive: true, capture: true });
            document.addEventListener('click', (ev) => {
              if (!ev.target || !ev.target.closest) return;
              if (ev.target.closest('[data-slic-rail-toggle]')) {
                burstGlue();
                return;
              }
              if (ev.target.closest(
                '[data-testid="stPopoverButton"], .st-key-slic_portal_composer_pills'
              )) {
                burstGlue();
              }
            }, true);
            window.__slicPortalComposerObs = new MutationObserver((muts) => {
              for (const m of muts) {
                if (m.type === 'attributes' && m.attributeName === 'class') {
                  burstGlue();
                  return;
                }
                if (m.addedNodes && m.addedNodes.length) {
                  burstGlue();
                  return;
                }
              }
              scheduleGlue();
            });
            window.__slicPortalComposerObs.observe(document.documentElement, {
              attributes: true, attributeFilter: ['class'],
            });
            window.__slicPortalComposerObs.observe(document.body, {
              childList: true, subtree: true,
            });
            const side = document.querySelector('[data-testid="stSidebar"]');
            if (side && typeof ResizeObserver !== 'undefined') {
              window.__slicPortalComposerRo = new ResizeObserver(burstGlue);
              window.__slicPortalComposerRo.observe(side);
            }
          }
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def render_portal_nav(*, nav_btn: Callable, is_admin: bool) -> None:
    inject_portal_css()
    # Search lives in sticky render_portal_rail_header(); only the list scrolls here.

    # Always render all cards — live filter is client-side as you type.
    cards = group_by_rig(st.session_state.get("portal_status"))
    cur = (st.session_state.get("portal_rig_id") or "").strip()
    if not cards:
        st.caption("No matching rigs")
    st.markdown(
        '<div class="slic-rail-rig-empty" hidden>No matching rigs</div>',
        unsafe_allow_html=True,
    )
    for card in cards:
        rid = card["id"]
        name = f"{card.get('name') or rid}"
        n_on = int(card.get("plc_online") or 0)
        n_tot = int(card.get("plc_total") or len(card.get("plcs") or []))
        # Connected PLC count beside the rig name (whole card is the click target).
        label = f"{name}  ·  {n_on} PLC" if n_tot else name
        online = (card.get("status") or "").strip().lower() == "online"
        status_cls = "online" if online else "offline"
        status_txt = "online" if online else "offline"
        active = "cur" if rid == cur else "idle"
        safe = _rail_key_part(rid)
        hay = " ".join(
            [
                name,
                rid,
                str(card.get("site") or ""),
                *[
                    f"{p.get('name') or ''} {p.get('host') or ''} {p.get('id') or ''}"
                    for p in (card.get("plcs") or [])
                ],
            ]
        ).lower()
        with st.container(key=f"slic_rail_rig_{status_cls}_{active}_{safe}"):
            st.markdown(
                f'<div class="slic-rail-rig-hit" data-slic-rig-q="{html.escape(hay, quote=True)}" '
                f'data-slic-rig-name="{html.escape(name, quote=True)}" '
                f'data-slic-rig-state="{status_txt}" hidden></div>'
                f'<div class="slic-rail-rig-status {status_cls}">'
                f'<span class="slic-rail-rig-dot" aria-hidden="true"></span>'
                f"{html.escape(status_txt)}"
                f"</div>",
                unsafe_allow_html=True,
            )
            if nav_btn(label, ":material/precision_manufacturing:", f"slic_nav_rig_{rid}"):
                open_portal_screen("rig", rig=rid, tab="overview")

    if is_admin and nav_btn("Question log", ":material/history:", "slic_portal_log"):
        open_portal_screen("log")
    render_portal_nav_foot()
    st.html(
        """
        <script>
        (() => {
          const applyRigFilter = () => {
            const input = document.querySelector('.st-key-portal_nav_rig_search input');
            if (!input) return;
            const q = (input.value || '').trim().toLowerCase();
            let shown = 0;
            document.querySelectorAll('[class*="st-key-slic_rail_rig_"]').forEach((card) => {
              const hit = card.querySelector('[data-slic-rig-q]');
              const hay = ((hit && hit.getAttribute('data-slic-rig-q')) || '').toLowerCase();
              const match = !q || hay.includes(q);
              const wrap = card.closest('[data-testid="stElementContainer"]') || card;
              wrap.style.display = match ? '' : 'none';
              if (match) shown += 1;
            });
            const empty = document.querySelector('.slic-rail-rig-empty');
            if (empty) {
              const host = empty.closest('[data-testid="stElementContainer"]') || empty;
              const showEmpty = !!q && shown === 0;
              host.style.display = showEmpty ? '' : 'none';
              empty.hidden = !showEmpty;
            }
          };
          const bind = () => {
            const input = document.querySelector('.st-key-portal_nav_rig_search input');
            if (!input) return;
            if (!input.dataset.slicFilterBound) {
              input.dataset.slicFilterBound = '1';
              input.addEventListener('input', applyRigFilter);
              input.addEventListener('keyup', applyRigFilter);
              input.addEventListener('change', applyRigFilter);
            }
            applyRigFilter();
          };
          const scheduleBind = () => {
            clearTimeout(window.__slicRigFilterTimer);
            window.__slicRigFilterTimer = setTimeout(bind, 100);
          };
          bind();
          setTimeout(bind, 120);
          // Hover label for rig icons (body-level so the scrolling rail can't clip it).
          if (!window.__slicRigTipBound) {
            window.__slicRigTipBound = true;
            const tip = document.createElement('div');
            tip.className = 'slic-rail-tip';
            document.body.appendChild(tip);
            const cardOf = (el) => el && el.closest && el.closest('[class*="st-key-slic_rail_rig_"]');
            document.addEventListener('mouseover', (ev) => {
              const card = cardOf(ev.target);
              if (!card) { tip.classList.remove('show'); return; }
              const hit = card.querySelector('[data-slic-rig-name]');
              if (!hit) return;
              const r = card.getBoundingClientRect();
              const state = hit.getAttribute('data-slic-rig-state') || '';
              tip.innerHTML = '';
              const dot = document.createElement('span');
              dot.className = 'dot ' + state;
              tip.appendChild(dot);
              tip.appendChild(document.createTextNode(hit.getAttribute('data-slic-rig-name') || ''));
              tip.style.top = Math.round(r.top + r.height / 2) + 'px';
              tip.style.left = Math.round(r.right + 10) + 'px';
              tip.classList.add('show');
            }, true);
            document.addEventListener('scroll', () => tip.classList.remove('show'), true);
          }
          if (!window.__slicRigFilterObs) {
            // Only watch the sidebar — observing all of document.body was expensive.
            window.__slicRigFilterObs = new MutationObserver(scheduleBind);
            const side = document.querySelector('[data-testid="stSidebar"]') || document.body;
            window.__slicRigFilterObs.observe(side, { childList: true, subtree: true });
          }
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def _mount_sticky_bar_fit() -> None:
    """Pin the sticky search/tab bar flush under the visible data bar.

    The data bar is painted fixed while stHeader reserves its own (different) height in
    flow, so the right offsets are only known after layout — measure and apply live.
    """
    st.html(
        """
        <script>
        (() => {
          const KEYS = ['slic_fleet_searchbar', 'slic_rig_tabs'];
          const dataBarBottom = () => {
            let b = 0;
            ['#slic-topbar-mirror', '.slic-topbar'].forEach((sel) => {
              const el = document.querySelector(sel);
              if (!el) return;
              const r = el.getBoundingClientRect();
              if (r.height > 4 && r.top <= 2) b = Math.max(b, r.bottom);
            });
            return b;
          };
          const scrollerOf = (el) => {
            let n = el.parentElement;
            while (n && n !== document.body) {
              const oy = getComputedStyle(n).overflowY;
              if ((oy === 'auto' || oy === 'scroll') && n.scrollHeight > n.clientHeight) return n;
              n = n.parentElement;
            }
            return null;
          };
          const fit = () => {
            KEYS.forEach((key) => {
              const inner = document.querySelector('.st-key-' + key);
              if (!inner) return;
              const wrap = inner.parentElement && inner.parentElement.matches('[data-testid="stLayoutWrapper"]')
                ? inner.parentElement : inner;
              const scroller = scrollerOf(wrap);
              const sTop = scroller ? scroller.getBoundingClientRect().top : 0;
              const sY = scroller ? scroller.scrollTop : (window.scrollY || 0);
              const barB = dataBarBottom();
              // Stick right under the data bar, whatever the scroll container is.
              const stickTop = Math.max(0, Math.round(barB - sTop));
              [wrap, inner].forEach((el) => {
                el.style.setProperty('position', 'sticky', 'important');
                el.style.setProperty('top', stickTop + 'px', 'important');
              });
              if (inner !== wrap) inner.style.setProperty('position', 'static', 'important');
              // Pull the bar up so, at the top of the page, it starts right under the data bar.
              // Only measure while unscrolled — a stuck bar no longer reports its natural spot.
              if (sY > 2) return;
              // The offset lives on the root element, not the bar: a new page's bar then paints in
              // place at once instead of jumping after this script measures it.
              wrap.style.removeProperty('margin-top');
              const curMt = parseFloat(getComputedStyle(wrap).marginTop) || 0;
              // Measure unstuck: sticky clamps the box at its top inset, which hid an overshoot
              // and made each pass creep a few px. No paint happens between these lines.
              wrap.style.setProperty('position', 'relative', 'important');
              wrap.style.setProperty('top', '0px', 'important');
              const naturalTop = wrap.getBoundingClientRect().top + sY - curMt;
              wrap.style.setProperty('position', 'sticky', 'important');
              wrap.style.setProperty('top', stickTop + 'px', 'important');
              const want = barB + 4;
              const mt = Math.min(0, Math.round(want - naturalTop));
              if (Math.abs(mt - curMt) > 1) {
                document.documentElement.style.setProperty('--slic-sticky-mt-' + key, mt + 'px');
                try { sessionStorage.setItem('slicStickyMt-' + key, String(mt)); } catch (e) {}
              }
            });
          };
          KEYS.forEach((key) => {
            const prop = '--slic-sticky-mt-' + key;
            if (document.documentElement.style.getPropertyValue(prop)) return;
            try {
              const saved = sessionStorage.getItem('slicStickyMt-' + key);
              if (saved !== null) document.documentElement.style.setProperty(prop, saved + 'px');
            } catch (e) {}
          });
          const burst = () => { fit(); [50, 200, 600].forEach((ms) => setTimeout(fit, ms)); };
          burst();
          if (!window.__slicStickyBarBound) {
            window.__slicStickyBarBound = true;
            window.addEventListener('resize', burst);
            let t = null;
            new MutationObserver(() => {
              clearTimeout(t);
              t = setTimeout(fit, 80);
            }).observe(document.body, { childList: true, subtree: true });

            // Page changes only: switching tabs within a rig keeps its tab bar and stays put.
            const NAV = [
              '.st-key-slic_portal_brand_home button',
              '[class*="st-key-slic_nav_rig_"] button',
              '[class*="st-key-slic_rig_tile_"] button',
              '[class*="st-key-plc_open_"] button',
            ].join(',');
            const isNav = (btn) => btn.matches(NAV)
              || (btn.closest('.st-key-rig_tab_seg') && btn.textContent.trim() === 'Rigs');
            const root = document.documentElement;
            let navAt = 0;
            let navTimer = null;
            const navDone = () => {
              const main = document.querySelector('[data-testid="stMain"]');
              const waited = performance.now() - navAt;
              const stale = main && main.querySelector('[data-stale="true"]');
              if ((waited > 250 && !stale) || waited > 2500) {
                root.classList.remove('slic-nav');
                clearInterval(navTimer);
                navTimer = null;
              }
            };
            document.addEventListener('click', (ev) => {
              const btn = ev.target.closest && ev.target.closest('button');
              if (!btn || btn.disabled || btn.getAttribute('aria-checked') === 'true' || !isNav(btn)) return;
              navAt = performance.now();
              root.classList.add('slic-nav');
              if (!navTimer) navTimer = setInterval(navDone, 60);
            }, true);
          }
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


_SECTION_TABS = (("Rigs", "fleet"), ("PLC Overview", "overview"), ("SlicBot", "chat"))


def render_section_tabs(
    active: str, cards: list[dict] | None = None, *, status_html: str = "",
) -> None:
    """Pinned Rigs / PLC Overview / SlicBot switcher (plus optional status bar) at the top."""
    labels = [lab for lab, _ in _SECTION_TABS]
    by_label = dict(_SECTION_TABS)
    cur_label = next((lab for lab, key in _SECTION_TABS if key == active), labels[0])
    with st.container(key="slic_rig_tabs"):
        # One stable key, value synced to the screen: a per-tab key remounted the control on
        # every switch, so the bar vanished for a frame and the page jumped up under it.
        # Only sync when the screen moved without a click here, so a fresh click isn't undone.
        if (
            st.session_state.get("_rig_tab_seg_for") != active
            or not st.session_state.get("rig_tab_seg")
        ):
            st.session_state["rig_tab_seg"] = cur_label
        st.session_state["_rig_tab_seg_for"] = active
        picked = st.segmented_control(
            "Section", options=labels,
            key="rig_tab_seg", label_visibility="collapsed",
            width="stretch",
        )
        if status_html:
            st.markdown(status_html, unsafe_allow_html=True)
    target = by_label.get(picked or cur_label, active)
    if target == active:
        return
    if target == "fleet":
        open_portal_screen("fleet")
    rid = (st.session_state.get("portal_rig_id") or "").strip()
    if not rid:
        if cards is None:
            cards = group_by_rig(st.session_state.get("portal_status"))
        rid = (cards[0].get("id") or "") if cards else ""
    if not rid:
        st.session_state.portal_stub = "Add a rig first to open PLC Overview or SlicBot."
        open_portal_screen("fleet")
    open_portal_screen(
        "rig", rig=rid, tab=target,
        scope=st.session_state.get("portal_chat_scope") if target == "chat" else None,
    )


def show_fleet_overview(*, is_admin: bool, status_rows: list[dict] | None = None) -> None:
    """Rigs overview page (internal screen key remains 'fleet')."""
    inject_portal_css()
    rows = status_rows if status_rows is not None else fleet.check_all()
    cards = group_by_rig(rows)

    with st.container(key="slic_fleet_searchbar"):
        f1, f2 = st.columns([2, 1], vertical_alignment="center")
    with f1:
        q = st.text_input(
            "Search", placeholder="Search rig, PLC…",
            label_visibility="collapsed", key="fleet_search",
        )
    with f2:
        filt = st.segmented_control(
            "Filter", options=["All", "Online", "Alarm", "Offline"],
            default=st.session_state.get("fleet_filter", "All"),
            key="fleet_filter", label_visibility="collapsed",
        )
    if stub := st.session_state.pop("portal_stub", None):
        st.info(stub)

    shown = list(cards)
    qn = (q or "").strip().lower()
    if qn:
        shown = [
            c for c in shown
            if qn in (c.get("name") or "").lower()
            or qn in (c.get("site") or "").lower()
            or any(
                qn in (p.get("name") or "").lower() or qn in (p.get("host") or "")
                for p in c.get("plcs") or []
            )
        ]
    if filt == "Online":
        shown = [c for c in shown if c.get("status") == "Online"]
    elif filt == "Offline":
        shown = [c for c in shown if c.get("status") != "Online"]
    elif filt == "Alarm":
        shown = []

    if not shown:
        st.info("No rigs match. Add one under Admin → Add / edit / remove rig.")
        if is_admin and st.button("Add / edit rigs", key="fleet_goto_add"):
            open_portal_screen("add_rig")
        _mount_sticky_bar_fit()
        return

    with st.container(key="slic_page_fleet"):
        for i in range(0, len(shown), 2):
            cols = st.columns(2)
            for j, col in enumerate(cols):
                if i + j >= len(shown):
                    break
                with col:
                    _rig_card(shown[i + j])
    st.markdown('<div class="slic-page-bottom-room"></div>', unsafe_allow_html=True)
    _mount_sticky_bar_fit()


def _rig_card(c: dict) -> None:
    rid = c.get("id") or ""
    online = (c.get("status") or "") == "Online"
    tone = "online" if online else "offline"
    chips = "".join(
        f'<span class="slic-chip {"ok" if p.get("online") else "off"}">'
        f'{_esc(p.get("name") or p.get("id"))}</span>'
        for p in c.get("plcs") or []
    )
    with st.container(key=f"slic_rig_tile_{tone}_{_rail_key_part(rid)}"):
        _rig_card_body(c, chips, tone)
        if st.button("Open", key=f"open_rig_{rid}", type="tertiary"):
            open_portal_screen("rig", rig=rid, tab="overview")


def _rig_card_body(c: dict, chips: str, tone: str) -> None:
    st.markdown(
        f'<div class="slic-rig-card slic-rig-card-{tone}">'
        f'<div style="display:flex;justify-content:space-between;gap:0.5rem;">'
        f'<div><div style="font-family:Space Grotesk,sans-serif;font-size:1.15rem;font-weight:700;">'
        f'{_esc(c.get("name"))}</div>'
        f'<div style="font-size:0.82rem;color:var(--muted-foreground);">{_esc(c.get("site") or "—")}</div></div>'
        f'{badge_html(c.get("status") or "Offline")}</div>'
        f'<div style="font-size:0.78rem;color:var(--muted-foreground);margin:0.55rem 0;">'
        f'Collector: <b>{_esc(c.get("collector"))}</b> · Last upload: <b>{_esc(c.get("upload"))}</b>'
        f' <span class="slic-badge stub">placeholder</span></div>'
        f'<div>{chips}</div></div>',
        unsafe_allow_html=True,
    )


def show_rig_page(
    *,
    ask_fn: Callable[[str], None],
    user: str,
    role: str,
    is_admin: bool,
    restore_history: Callable[[str], list] | None = None,
) -> None:
    inject_portal_css()
    rid = (st.session_state.get("portal_rig_id") or "").strip()
    status_rows = st.session_state.get("portal_status") or fleet.check_all()
    plcs = plcs_for_rig(rid, status_rows)
    if not rid:
        st.warning("Select a rig from Rigs.")
        if st.button("Back to Rigs"):
            open_portal_screen("fleet")
        return

    cards = group_by_rig(status_rows)
    card = next((c for c in cards if c["id"] == rid), None)
    status = (card or {}).get("status") or "Offline"
    site = (card or {}).get("site") or "—"

    tab = (st.session_state.get("portal_rig_tab") or "overview").lower()
    old = st.session_state.pop("portal_fleet_tool", None)
    if old in ("Chat Bot", "Chat", "SlicBot"):
        tab = "chat"
    elif old in ("PLC", "Overview", "Status", "PLC Overview"):
        tab = "overview"
    # Knowledgebase is no longer a section tab; old links land on PLC Overview.
    if tab not in ("overview", "chat"):
        tab = "overview"
    st.session_state.portal_rig_tab = tab

    render_section_tabs(tab, cards, status_html=_plc_status_bar_html(rid, plcs, site))
    new_tab = tab
    _kb_drawer(rid)
    _doc_panel(rid)
    _mount_right_panels()

    if new_tab == "overview":
        # Rig id in the key: a new rig mounts a new block, which plays the page-in animation.
        with st.container(key=f"slic_rig_overview_body_{_rail_key_part(rid)}"):
            _rig_overview(rid, plcs, is_admin=is_admin)
    elif new_tab == "chat":
        _rig_chat(rid, plcs, ask_fn=ask_fn, user=user, role=role, restore_history=restore_history)
    else:
        _rig_kb(rid, is_admin=is_admin, user=user)
    _mount_sticky_bar_fit()


def _selected_plc(plcs: list[dict]) -> dict | None:
    """PLC the chat reads from: the bound one, else the first online, else the first."""
    if not plcs:
        return None
    pid = st.session_state.get("fleet_plc_id") or ""
    return (
        next((p for p in plcs if p.get("id") == pid), None)
        or next((p for p in plcs if p.get("online")), None)
        or plcs[0]
    )


def _plc_status_bar_html(rid: str, plcs: list[dict], site: str) -> str:
    p = _selected_plc(plcs)
    if p is None:
        return (
            f'<div class="slic-plc-bar"><b>{_esc(rid)}</b>'
            f'<span class="sep">·</span>No PLC registered</div>'
        )
    online = bool(p.get("online"))
    uptime = p.get("uptime_label") or "Uptime unknown"

    def light(label: str, state: str, tip: str) -> str:
        return f'<span class="light" title="{_esc(tip)}"><span class="dot {state}"></span>{label}</span>'

    # Collector link isn't wired yet; the PC counts as up when a PLC answers through it.
    pc_up = any(x.get("online") for x in plcs)
    lights = "".join((
        light("Collector", "unknown", "SLIC Collector: no link yet"),
        light("PC", "online" if pc_up else "offline", "Rig PC reachable" if pc_up else "Rig PC unreachable"),
        light("PLC", "online" if online else "offline", "PLC online" if online else "PLC offline"),
    ))
    parts = [
        f'<b>{_esc(_plc_short_name(p, rid))}</b>',
        f'<span class="lights">{lights}</span>',
        _esc(uptime),
        f'{_esc(rid)}{" · " + _esc(site) if site and site != "—" else ""}',
    ]
    if len(plcs) > 1:
        n_on = sum(1 for x in plcs if x.get("online"))
        parts.append(f"{n_on}/{len(plcs)} PLCs online")
    items = "".join(f'<span class="part">{x}</span>' for x in parts)
    return f'<div class="slic-plc-bar">{items}</div>'


def _rig_overview(rid: str, plcs: list[dict], *, is_admin: bool) -> None:
    st.markdown("#### Site")
    a, b, c, d = st.columns(4)
    for col, label, val in (
        (a, "SLIC Collector", "No link"),
        (b, "Last upload", "—"),
        (c, "Local buffer", "—"),
        (d, "Tags read", "—"),
    ):
        with col:
            st.markdown(
                f'<div class="slic-card"><div class="label">{label}</div>'
                f'<div class="slic-card-val" style="font-weight:600;margin-top:0.35rem;">'
                f'{_esc(val)}</div>'
                f'<div class="slic-badge stub" style="margin-top:0.4rem;">placeholder</div></div>',
                unsafe_allow_html=True,
            )

    st.markdown("#### PLCs")
    if not plcs:
        st.info("No PLCs registered for this rig yet.")
    else:
        for i in range(0, len(plcs), 2):
            cols = st.columns(2)
            for j, col in enumerate(cols):
                if i + j >= len(plcs):
                    break
                with col:
                    _plc_card(rid, plcs[i + j])

    if is_admin and st.button("+ Add PLC to this rig", key=f"add_plc_link_{rid}"):
        open_portal_screen("add_rig")

    _rig_live_values(rid, plcs)


def _plc_card(rid: str, p: dict) -> None:
    pid = p.get("id") or ""
    status = "Online" if p.get("online") else "Offline"
    title = _plc_short_name(p, rid)
    st.markdown(
        f'<div class="slic-plc-card">'
        f'<div style="display:flex;justify-content:space-between;gap:0.5rem;align-items:flex-start;">'
        f'<strong>{_esc(title)}</strong>{badge_html(status)}</div>'
        f'<div class="slic-mono" style="margin:0.35rem 0;">{_esc(p.get("host") or "—")}</div>'
        f'<div style="font-size:0.82rem;">Alarms <span class="slic-badge stub">placeholder</span></div>'
        f'</div>',
        unsafe_allow_html=True,
    )
    a, b = st.columns(2)
    with a:
        if st.button("Open", key=f"plc_open_{pid}", use_container_width=True):
            open_portal_screen("plc", rig=rid, plc_id=pid)
    with b:
        if st.button("Ask", key=f"plc_ask_{pid}", use_container_width=True):
            open_portal_screen("rig", rig=rid, tab="chat", scope="rig")


def _rig_live_values(rid: str, plcs: list[dict]) -> None:
    st.markdown("#### Live values")
    if not plcs:
        st.caption("Register a PLC to see live tag values here.")
        return

    hdr, btn = st.columns([4, 1])
    with hdr:
        st.caption("Read-only snapshot from each PLC on this rig.")
    with btn:
        if st.button("Refresh", key=f"rig_live_ref_{rid}", use_container_width=True):
            for p in plcs:
                pid = p.get("id") or ""
                if pid:
                    st.session_state.pop(f"portal_rig_snap_{pid}", None)

    for p in plcs:
        pid = p.get("id") or ""
        title = _plc_short_name(p, rid)
        with st.expander(title, expanded=len(plcs) == 1):
            # An unreachable PLC holds the OPC read for the full PLC_TIMEOUT (twice, with
            # the retry), so only read PLCs that answered the last ping.
            if not p.get("online"):
                st.caption("Offline — no live values (PLC did not answer the last ping).")
                continue
            cache_key = f"portal_rig_snap_{pid}"
            snap = st.session_state.get(cache_key)
            if snap is None:
                try:
                    plc.set_url(p.get("opc_url") or "")
                    snap = plc.read_snapshot(_active_pack(p))
                    st.session_state[cache_key] = snap
                except Exception as e:
                    st.error(f"Could not read snapshot: {e}")
                    continue
            if (snap or {}).get("error"):
                st.warning(snap["error"])
                continue
            if (snap or {}).get("time"):
                st.caption(f"Snapshot time: {snap['time']}")
            vals = (snap or {}).get("values") or {}
            live = ""
            try:
                live = ai.live_text(snap) if snap else ""
            except Exception:
                live = ""
            if live:
                st.code(live[:2500], language=None)
            elif vals:
                st.code(
                    "\n".join(f"{k}: {v}" for k, v in list(vals.items())[:40]),
                    language=None,
                )
            else:
                st.caption("No live values in snapshot.")
            st.markdown(
                '<div class="slic-readonly" style="margin-top:0.5rem;">Read-only · no PLC writes</div>',
                unsafe_allow_html=True,
            )


def _ensure_scoped_conv(
    user: str, role: str, rig_id: str, scope: str,
    restore_history: Callable[[str], list] | None = None,
) -> str:
    sc, pid = logdb.normalize_scope(scope)
    cid = logdb.find_or_create_scoped_conversation(
        user_id=user, role=role, rig_id=rig_id, scope=sc, plc_id=pid,
    )
    st.session_state.conv_id = cid
    st.session_state.portal_chat_scope = sc
    st.session_state.portal_chat_plc_id = pid
    if restore_history:
        st.session_state.history = restore_history(cid)
    else:
        hist = []
        for row in logdb.conversation(cid, user_name=user, role=role):
            hist.append({
                "q": row.get("question_text") or "",
                "a": row.get("answer_text") or "",
                "qid": row.get("question_id"),
                "tech_notes": row.get("tech_notes") or "",
                "live_text": "", "values": {}, "live_time": None,
                "model": row.get("model") or "",
                "latency_ms": row.get("latency_ms") or 0,
            })
        st.session_state.history = hist
    return cid


def _bind_plc_for_ask(rid: str, scope: str) -> None:
    sc, _ = logdb.normalize_scope(scope)
    plcs = plcs_for_rig(rid, st.session_state.get("portal_status"))
    target = None
    if sc != "rig":
        for p in plcs:
            if (p.get("id") or "") == sc:
                target = p
                break
    if target is None and plcs:
        target = plcs[0]
    if target:
        st.session_state.fleet_plc_id = target["id"]
        st.session_state.portal_rig_id = rid
        st.session_state.portal_chat_scope = sc
        try:
            plc.set_url(target.get("opc_url") or "")
        except Exception:
            pass


def _rig_chat(
    rid: str, plcs: list[dict], *, ask_fn: Callable[[str], None],
    user: str, role: str, restore_history: Callable[[str], list] | None = None,
) -> None:
    cur = "rig"
    cur_label = "Whole rig"
    st.session_state.portal_chat_scope = cur

    bound = f"{rid}:{cur}"
    if not st.session_state.get("conv_id") or st.session_state.get("_portal_scope_bound") != bound:
        _ensure_scoped_conv(user, role, rid, cur, restore_history)
        st.session_state._portal_scope_bound = bound

    # Composer prefs live under the chat box (Cursor-style). Defaults for first paint.
    if "portal_answer_style" not in st.session_state:
        st.session_state.portal_answer_style = "Technician"
    if "chat_response_mode" not in st.session_state:
        st.session_state.chat_response_mode = "non_responsive"
    style = st.session_state.get("portal_answer_style") or "Technician"
    st.session_state.portal_ask_role = (
        "Technician" if style in ("Technician", "Electrician") else "Driller"
    )

    # Composer first so a submitted question can show in the pane with a Stop button.
    with st.bottom:
        with st.container(key="slic_portal_composer"):
            prompt = st.chat_input(f"Ask about {rid} · {cur_label}…")
            _show_portal_composer_pills(rid=rid)
            stop_slot = st.empty()
        _mount_portal_composer_pills()
    prompt = (prompt or "").strip()

    if st.session_state.pop("portal_ask_stopped", False):
        st.toast("Stopped")

    hist = st.session_state.get("history") or []
    with st.container(key="slic_portal_chat_pane"):
        if not hist and not prompt:
            st.caption(f"Ask about {rid} · {cur_label}. Every question is logged with scope.")
        for turn in hist:
            with st.chat_message("user"):
                st.markdown(turn.get("q") or "")
            with st.chat_message("assistant"):
                st.caption(f"SLICBOT · {cur_label} · {style}")
                st.markdown(turn.get("a") or "")
                st.caption(f"{turn.get('latency_ms') or 0} ms")
                if turn.get("tech_notes") and role in ("Technician", "Admin"):
                    with st.expander("Tech notes"):
                        st.markdown(turn["tech_notes"])
                qid = turn.get("qid")
                if qid and st.button("Flag this answer", key=f"flag_{qid}"):
                    try:
                        logdb.log_feedback(int(qid), "flag", "Flagged from Portal chat")
                        st.toast("Flagged in question log")
                    except Exception as e:
                        st.warning(str(e))

        if prompt:
            with st.chat_message("user"):
                st.markdown(prompt)
            with st.chat_message("assistant"):
                st.caption(f"SLICBOT · {cur_label} · {style}")
                st.markdown(
                    '<div class="slic-thinking">Looking for an answer…</div>',
                    unsafe_allow_html=True,
                )

    if prompt:
        st.session_state.portal_pending_q = prompt
        stop_slot.button(
            "",
            icon=":material/stop:",
            key="slic_portal_stop",
            help="Stop",
            on_click=_stop_portal_ask,
        )
        _bind_plc_for_ask(rid, cur)
        ask_fn(prompt)
        st.session_state.pop("portal_pending_q", None)
        st.rerun()


def _open_doc(doc_id: str) -> None:
    st.session_state.portal_doc_open = doc_id
    st.session_state.portal_kb_open = False


def _close_doc() -> None:
    st.session_state.pop("portal_doc_open", None)


def _set_kb_open(open_: bool) -> None:
    st.session_state.portal_kb_open = open_


_KB_GROUPS = (
    ("Manuals", ":material/menu_book:",
     ("manual", "guide", "handbook", "procedure", "instruction", "sop")),
    ("Drawings", ":material/architecture:",
     ("drawing", "dwg", "schematic", "diagram", "p&id", "pid", "wiring", "layout", "electrical")),
    ("PDFs", ":material/picture_as_pdf:", ()),
)


def _kb_group(doc: dict) -> str:
    text = " ".join(
        str(doc.get(k) or "") for k in ("title", "file_name", "notes")
    ).lower()
    for name, _icon, words in _KB_GROUPS:
        if any(w in text for w in words):
            return name
    return "PDFs"


def _mount_right_panels() -> None:
    """Right-side panels (knowledge base drawer, document viewer).

    - Edge chevron lives on <body>: Portal ancestors can capture position:fixed,
      which pulls it off the viewport edge.
    - Keeps the fixed composer beside the open panel (other scripts pin stBottom
      with inline styles, so CSS alone cannot move it).
    - Closing clicks add a class right away so the panel slides out while
      Streamlit reruns, instead of vanishing after it.
    """
    st.html(
        """
        <script>
        (() => {
          const root = document.documentElement;
          const panelOpen = (sel, closingCls) =>
            !!document.querySelector(sel) && !root.classList.contains(closingCls);
          const fitComposer = () => {
            const bottom = document.querySelector('[data-testid="stBottom"]');
            if (!bottom) return;
            let want = null;
            const doc = panelOpen('.st-key-slic_doc_panel', 'slic-doc-closing')
              && document.querySelector('.st-key-slic_doc_panel');
            const kb = panelOpen('.st-key-slic_kb_drawer', 'slic-kb-closing')
              && document.querySelector('.st-key-slic_kb_drawer');
            const panel = doc || kb;
            if (panel) want = panel.offsetWidth + 'px';
            else if (!document.querySelector('.st-key-slic_kb_rail')) want = '0px';
            if (want !== null && bottom.style.getPropertyValue('right') !== want) {
              bottom.style.setProperty('right', want, 'important');
            }
          };
          const syncEdge = () => {
            let tab = document.getElementById('slic-kb-edge');
            const btn = document.querySelector('.st-key-slic_kb_toggle button');
            if (!btn) {
              if (tab) tab.style.display = 'none';
              return;
            }
            if (!tab) {
              tab = document.createElement('button');
              tab.id = 'slic-kb-edge';
              tab.type = 'button';
              // No literal tags in this script: Streamlit's sanitizer drops it if any.
              const ns = 'http://www.w3.org/2000/svg';
              const svg = document.createElementNS(ns, 'svg');
              const attrs = { viewBox: '0 0 24 24', width: '16', height: '16', fill: 'none',
                stroke: 'currentColor', 'stroke-width': '2.25', 'stroke-linecap': 'round',
                'stroke-linejoin': 'round' };
              for (const k in attrs) svg.setAttribute(k, attrs[k]);
              const path = document.createElementNS(ns, 'path');
              path.setAttribute('d', 'M15 18l-6-6 6-6');
              svg.appendChild(path);
              tab.appendChild(svg);
              tab.addEventListener('click', () => {
                const b = document.querySelector('.st-key-slic_kb_toggle button');
                if (b) b.click();
              });
              document.body.appendChild(tab);
            }
            const drawer = panelOpen('.st-key-slic_kb_drawer', 'slic-kb-closing')
              && document.querySelector('.st-key-slic_kb_drawer');
            const doc = panelOpen('.st-key-slic_doc_panel', 'slic-doc-closing');
            tab.style.display = doc ? 'none' : 'flex';
            tab.classList.toggle('is-open', !!drawer);
            tab.title = drawer ? 'Collapse' : 'Knowledge base';
            const want = drawer ? (drawer.offsetWidth + 'px') : '0px';
            if (tab.style.getPropertyValue('--slic-kb-edge-right') !== want) {
              tab.style.setProperty('--slic-kb-edge-right', want);
            }
          };
          const sync = () => {
            // A closing panel is gone once Streamlit drops it; clear the flag.
            if (!document.querySelector('.st-key-slic_kb_drawer')) root.classList.remove('slic-kb-closing');
            if (!document.querySelector('.st-key-slic_doc_panel')) root.classList.remove('slic-doc-closing');
            syncEdge();
            fitComposer();
          };
          window.__slicRightPanelsSync = sync;
          sync();
          [60, 250, 800].forEach((ms) => setTimeout(sync, ms));
          if (!window.__slicRightPanelsBound) {
            window.__slicRightPanelsBound = true;
            const OUT_MS = 200;
            const closing = (cls) => {
              root.classList.add(cls);
              window.__slicRightPanelsSync();
              // Rerun failed or was cancelled: let the panel come back.
              setTimeout(() => root.classList.remove(cls), 4000);
            };
            // Hold a close click until the slide-out ends, then replay it. A local rerun
            // removes the panel in well under OUT_MS, which would cut the animation.
            const deferClose = (e, el, cls) => {
              if (el.__slicPass) { el.__slicPass = false; return; }
              e.preventDefault();
              e.stopImmediatePropagation();
              closing(cls);
              setTimeout(() => { el.__slicPass = true; el.click(); }, OUT_MS);
            };
            document.addEventListener('click', (e) => {
              const t = e.target;
              if (!t || !t.closest) return;
              const kbOpen = !!document.querySelector('.st-key-slic_kb_drawer');
              const kbClose = t.closest('#slic-kb-edge, .st-key-slic_kb_tab_close button');
              if (kbOpen && kbClose) return deferClose(e, kbClose, 'slic-kb-closing');
              const docClose = t.closest('.st-key-slic_doc_close button');
              if (docClose) return deferClose(e, docClose, 'slic-doc-closing');
              // Opening a document swaps the drawer for the viewer; no need to wait.
              if (kbOpen && t.closest('[class*="st-key-slic_kb_doc_"] button')) closing('slic-kb-closing');
            }, true);
            window.addEventListener('resize', () => window.__slicRightPanelsSync());
            let queued = false;
            new MutationObserver(() => {
              if (queued) return;
              queued = true;
              requestAnimationFrame(() => {
                queued = false;
                window.__slicRightPanelsSync();
              });
            }).observe(document.body, { childList: true, subtree: true });
          }
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def _kb_drawer(rid: str) -> None:
    """Right-edge chevron that slides out the rig's knowledge base."""
    is_open = bool(st.session_state.get("portal_kb_open"))
    with st.container(key="slic_kb_toggle_box"):
        st.button(
            "Knowledge base", key="slic_kb_toggle",
            on_click=_set_kb_open, args=(not is_open,),
        )
    if not is_open:
        return

    docs = knowledge.list_docs(rig_id=rid, limit=200)
    open_id = st.session_state.get("portal_doc_open")
    with st.container(key="slic_kb_drawer"):
        with st.container(key="slic_kb_drawer_head", horizontal=True,
                          vertical_alignment="center", gap="small"):
            st.button("", icon=":material/chevron_right:", type="tertiary",
                      key="slic_kb_tab_close", help="Collapse",
                      on_click=_set_kb_open, args=(False,))
            st.markdown('<div class="slic-kb-drawer-title">Knowledge base</div>',
                        unsafe_allow_html=True)
        q = st.text_input(
            "Search documents", key="slic_kb_q", placeholder="Search documents",
            label_visibility="collapsed",
        ).strip().lower()
        if q:
            docs = [
                d for d in docs
                if q in " ".join(str(d.get(k) or "") for k in ("title", "file_name", "notes")).lower()
            ]
        if not docs:
            st.caption(
                "No matches." if q
                else f"No documents for {rid} yet. Upload them under Settings → Documents."
            )
            return
        grouped: dict[str, list[dict]] = {}
        for d in docs:
            grouped.setdefault(_kb_group(d), []).append(d)
        for name, icon, _words in _KB_GROUPS:
            items = grouped.get(name) or []
            if not items:
                continue
            st.markdown(
                f'<div class="slic-kb-group">{name}<span>{len(items)}</span></div>',
                unsafe_allow_html=True,
            )
            for d in items:
                did = d.get("id") or ""
                st.button(
                    d.get("title") or d.get("file_name") or "document",
                    key=f"slic_kb_doc_{did}", icon=icon,
                    type="secondary" if did == open_id else "tertiary",
                    width="stretch", on_click=_open_doc, args=(did,),
                )


@st.cache_data(show_spinner=False, max_entries=8)
def _pdf_b64(path: str, mtime: float) -> str:
    import base64
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def _doc_panel(rid: str) -> None:
    """Claude-style document pane docked right; the chat column shrinks beside it."""
    doc_id = st.session_state.get("portal_doc_open")
    if not doc_id:
        return
    doc = knowledge.get_doc(doc_id)
    path = knowledge.file_path(doc) if doc else None
    if not doc or not path or not path.is_file():
        st.session_state.pop("portal_doc_open", None)
        return

    title = doc.get("title") or doc.get("file_name") or "Document"
    with st.container(key="slic_doc_panel"):
        with st.container(key="slic_doc_head", horizontal=True,
                          vertical_alignment="center", gap="small"):
            st.markdown(f'<div class="slic-doc-title">{_esc(title)}</div>', unsafe_allow_html=True)
            st.download_button(
                "", data=path.read_bytes(), file_name=doc.get("file_name") or "document.pdf",
                mime=doc.get("mime") or "application/pdf",
                icon=":material/download:", type="tertiary", key="slic_doc_dl",
                help="Download",
            )
            st.button("", icon=":material/close:", type="tertiary", key="slic_doc_close",
                      help="Close", on_click=_close_doc)
        mtime = path.stat().st_mtime
        b64 = _pdf_b64(str(path), mtime)
        ver = f"{doc_id}:{int(mtime)}"
        # Built in the main page (not a sandboxed component frame — Chrome refuses PDFs
        # there) from a blob: URL (data: PDFs are blocked in frames).
        st.html(
            f"""
            <div class="slic-doc-view"></div>
            <script>
            (() => {{
              const ver = {ver!r};
              const mount = () => {{
                const host = document.querySelector('.st-key-slic_doc_panel .slic-doc-view');
                if (!host) return false;
                const have = host.querySelector('iframe');
                if (have && have.dataset.ver === ver) return true;
                if (window.__slicDocUrl && window.__slicDocVer !== ver) {{
                  URL.revokeObjectURL(window.__slicDocUrl);
                  window.__slicDocUrl = null;
                }}
                if (!window.__slicDocUrl) {{
                  const raw = atob("{b64}");
                  const buf = new Uint8Array(raw.length);
                  for (let i = 0; i < raw.length; i++) buf[i] = raw.charCodeAt(i);
                  window.__slicDocUrl = URL.createObjectURL(new Blob([buf], {{ type: 'application/pdf' }}));
                  window.__slicDocVer = ver;
                }}
                host.innerHTML = '';
                const f = document.createElement('iframe');
                f.dataset.ver = ver;
                f.src = window.__slicDocUrl;
                f.title = 'Document';
                host.appendChild(f);
                return true;
              }};
              if (!mount()) [60, 200, 600].forEach((ms) => setTimeout(mount, ms));
            }})();
            </script>
            """,
            unsafe_allow_javascript=True,
        )


def _stop_portal_ask() -> None:
    q = st.session_state.pop("portal_pending_q", None)
    if q:
        st.session_state.setdefault("history", []).append({
            "q": q, "a": "_Stopped — no answer._", "qid": None, "tech_notes": "",
            "live_text": "", "values": {}, "live_time": None,
            "model": "", "latency_ms": 0,
        })
    st.session_state.portal_ask_stopped = True


def _rig_kb(rid: str, *, is_admin: bool, user: str) -> None:
    st.markdown(
        f"What SLICBOT knows about **{_esc(rid)}**. Answers can only use what is listed "
        "here plus live values."
    )
    docs = knowledge.list_docs(rig_id=rid, limit=100)
    if not docs:
        st.info("No knowledge documents for this rig yet.")
    else:
        st.dataframe(
            [{
                "Document": d.get("title") or d.get("file_name") or "—",
                "Type": d.get("mime") or "—",
                "PLC": "All",
                "Version": "—",
                "Updated": d.get("uploaded_at") or "—",
                "Used by bot": "Yes",
            } for d in docs],
            use_container_width=True, hide_index=True,
        )
    st.caption("Uploading a document never changes anything in a PLC.")
    if is_admin:
        with st.expander("+ Add document (PDF)"):
            up = st.file_uploader("PDF", type=["pdf"], key=f"kb_up_{rid}")
            title = st.text_input("Title", key=f"kb_title_{rid}")
            if up and st.button("Save", key=f"kb_save_{rid}"):
                _, err = knowledge.add_pdf(
                    data=up.getvalue(), file_name=up.name or "doc.pdf",
                    title=title, rig_id=rid, uploaded_by=user,
                )
                if err:
                    st.error(err)
                else:
                    st.success("Uploaded.")
                    st.rerun()


def show_plc_detail() -> None:
    inject_portal_css()
    rid = (st.session_state.get("portal_rig_id") or "").strip()
    pid = (st.session_state.get("portal_plc_id") or "").strip()
    row = get_plc(pid)
    if not row or (row.get("rig_id") or "") != rid:
        st.warning("PLC not found.")
        if st.button("Back to Rigs", key="plc_missing_back"):
            open_portal_screen("fleet")
        return

    pname = row.get("name") or pid
    st.markdown(
        f'<div class="slic-crumb">Rigs / {_esc(rid)} / {_esc(pname)}</div>',
        unsafe_allow_html=True,
    )
    t1, t2 = st.columns([4, 1])
    with t1:
        st.markdown(f'<div class="slic-h1">{_esc(pname)}</div>', unsafe_allow_html=True)
        st.caption(
            f"Host {row.get('host') or '—'} · OPC UA read-only · pack {_active_pack(row)}"
        )
    with t2:
        if st.button("Ask →", key="plc_ask_deeplink", type="primary", use_container_width=True):
            open_portal_screen("rig", rig=rid, tab="chat", scope="rig")

    st.markdown(
        '<div class="slic-placeholder">Active alarms — placeholder (not wired yet).</div>',
        unsafe_allow_html=True,
    )
    tabs = st.tabs(["Live", "Program", "Alarms", "Connection"])
    with tabs[0]:
        _plc_live(row)
    with tabs[1]:
        info = fleetdb.get_info(pid)
        prog = fleetdb.program_path(info) if info else None
        if prog and prog.exists():
            st.success(f"Program on file: {prog.name}")
        else:
            st.markdown(
                '<div class="slic-placeholder">No program pack stored for this PLC.</div>',
                unsafe_allow_html=True,
            )
        st.caption(f"Active pack: {_active_pack(row)}")
    with tabs[2]:
        st.markdown(
            '<div class="slic-placeholder">Alarm history — placeholder.</div>',
            unsafe_allow_html=True,
        )
    with tabs[3]:
        st.text_input("OPC UA endpoint", value=row.get("opc_url") or "", disabled=True)
        st.text_input("Host", value=row.get("host") or "", disabled=True)
        st.caption("Access: Read-only user, no write rights.")
        st.markdown(
            '<div class="slic-placeholder">Collector / equipment YAML — placeholder.</div>',
            unsafe_allow_html=True,
        )
        if row.get("notes"):
            st.markdown("**Notes**")
            st.write(row["notes"])

    if st.button("← Back to rig", key="plc_back_rig"):
        open_portal_screen("rig", rig=rid, tab="overview")


def _plc_live(row: dict) -> None:
    st.caption("Live tag snapshot (read-only).")
    if st.button("Refresh live", key=f"plc_live_ref_{row.get('id')}"):
        st.session_state.pop("portal_plc_snap", None)
    try:
        plc.set_url(row.get("opc_url") or "")
    except Exception:
        pass
    snap = st.session_state.get("portal_plc_snap")
    if snap is None:
        try:
            snap = plc.read_snapshot(_active_pack(row))
            st.session_state.portal_plc_snap = snap
        except Exception as e:
            st.error(f"Could not read snapshot: {e}")
            return
    vals = (snap or {}).get("values") or {}
    if (snap or {}).get("time"):
        st.caption(f"Snapshot time: {snap['time']}")
    if not vals:
        st.info("No values in snapshot.")
        return
    st.dataframe(
        [{"Panel label / Tag": k, "Value": v, "Age": "—"} for k, v in list(vals.items())[:200]],
        use_container_width=True, hide_index=True,
    )
    st.markdown(
        '<div class="slic-placeholder" style="margin-top:0.75rem;">'
        "Trend (60 min from SLICDB) — placeholder.</div>",
        unsafe_allow_html=True,
    )
