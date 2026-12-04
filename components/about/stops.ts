/* The About section's story: where the camera stops, and what's written
   there. Words only from the site's existing About copy and the principles on
   the laptop's screen. They're real HTML (AboutSection), laid over the scene
   on the side the subject leaves free.

   node:  the model node to frame (null = the whole island). The three
          subject stops frame what stands on their platform (ARCH_Blueprint,
          LEAD_Team, FE_Board), so it reads
   frame: how much room around it (higher = further back; under 1 it may
          run into the screen's margins, never into the words)
   dir:   where the camera looks from
   side:  where the words go on a wide screen ('left' | 'right'); the camera
          frames the subject in the rest of the screen. On a tall screen the
          words take the top band and the subject the part below them. */
export interface AboutStop {
  id: string;
  node: string | null;
  frame: number;
  dir: [number, number, number];
  side: 'left' | 'right';
  title: string;
  lines: string[];
  chips?: string[];
}

// A sweep from the desk down the left, across to the right and up to the
// core. The platforms' labels face +Z and their tops catch the light from the
// right, so most views come from the front right; the frontend board faces
// the front, so its stop looks straight at it. Each subject platform carries
// what its words say (scripts/build-about-workspace.py): the system blueprint
// on ARCHITECTURE, the lead and the team on LEADERSHIP, the design-system
// board on FRONTEND. At the core everything but the cube goes dark
// (WorkspaceCanvas).
export const ABOUT_STOPS: AboutStop[] = [
  { id: 'intro', node: null, frame: 0.86, dir: [7, 3.2, 6], side: 'left',
    title: 'Lead by role, architect by craft.', lines: [] },
  { id: 'who', node: 'PLT_Desk', frame: 1.1, dir: [1.5, 3.4, 8], side: 'left',
    title: 'Ahnaf Hussain', lines: ['Head of Web Development at AurixLab', 'I design scalable systems and lead teams building modern web products.'] },
  { id: 'systems', node: 'ARCH_Blueprint', frame: 1.2, dir: [1.5, 6.5, 6], side: 'left',
    title: 'Systems Architecture', lines: ['Architecture-first: define the system before writing code.'] },
  { id: 'team', node: 'LEAD_Team', frame: 1.15, dir: [1.8, 3.6, 7], side: 'left',
    title: 'Team Leadership', lines: ['Lead by doing, not delegating.'] },
  { id: 'frontend', node: 'FE_Board', frame: 1.0, dir: [-1.3, 1.6, 7], side: 'right',
    title: 'Frontend Standards', lines: ['Set frontend standards used on every project.'],
    chips: ['WordPress', 'Next.js', 'TypeScript', 'Shopify', 'Python', 'SEO'] },
  { id: 'core', node: 'CUBE_Core', frame: 1.15, dir: [6, 5.2, 7], side: 'left',
    title: 'Raise the floor, not just the ceiling.', lines: [] },
];

/** The longest word of a title, in characters: sets how big it can be set
    and still fit its column (the display face is very wide). */
export const longestWord = (title: string) => Math.max(...title.split(/\s+/).map((w) => w.length));
