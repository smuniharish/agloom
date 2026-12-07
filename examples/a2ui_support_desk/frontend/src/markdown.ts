import { renderMarkdown } from '@a2ui/markdown-it'

const LINK_PROTOCOLS = new Set(['http:', 'https:', 'mailto:'])

/**
 * Render agent Markdown as sanitized HTML that cannot load remote content.
 *
 * Agent text can carry prompt-injected Markdown, so images become their alt
 * text (no request leaves the browser while rendering), links keep only
 * http(s) and mailto targets and open in a new tab without an opener.
 */
export const renderSafeMarkdown: typeof renderMarkdown = async (value, options) => {
  const template = document.createElement('template')
  template.innerHTML = await renderMarkdown(value, options)
  for (const image of template.content.querySelectorAll('img')) {
    image.replaceWith(image.getAttribute('alt') ?? '')
  }
  for (const link of template.content.querySelectorAll('a')) {
    if (!isAllowedLink(link.getAttribute('href'))) {
      link.replaceWith(...link.childNodes)
      continue
    }
    link.target = '_blank'
    link.rel = 'noopener noreferrer'
  }
  return template.innerHTML
}

function isAllowedLink(href: string | null): boolean {
  if (!href) return false
  try {
    return LINK_PROTOCOLS.has(new URL(href, window.location.href).protocol)
  } catch {
    return false
  }
}
