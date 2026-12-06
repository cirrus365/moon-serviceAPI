// The page is static; change this URL when using a different API deployment.
const API_BASE = 'https://moon-api.noip.at';

const form = document.querySelector('#query-form');
const status = document.querySelector('#status');
const content = document.querySelector('#result-content');
const empty = document.querySelector('#empty');
const rawDetails = document.querySelector('#raw-details');
const rawOutput = document.querySelector('#raw-output');
const submit = document.querySelector('#submit');

const phases = {
  'New Moon': '🌑',
  'Waxing Crescent': '🌒',
  'First Quarter': '🌓',
  'Waxing Gibbous': '🌔',
  'Full Moon': '🌕',
  'Waning Gibbous': '🌖',
  'Last Quarter': '🌗',
  'Waning Crescent': '🌘',
};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function display(value, suffix = '') {
  return value === null || value === undefined || value === '' ? 'Not available' : `${value}${suffix}`;
}

function number(value, digits = 0, suffix = '') {
  return typeof value === 'number' && Number.isFinite(value)
    ? `${value.toLocaleString(undefined, { maximumFractionDigits: digits })}${suffix}`
    : 'Not available';
}

function makeHero(icon, label, title, description, tag) {
  const hero = element('div', 'panel hero');
  const visual = element('span', 'moon-emoji', icon);
  visual.setAttribute('aria-hidden', 'true');
  const text = element('div');
  text.append(element('div', 'section-label', label), element('h3', '', title), element('p', '', description));
  if (tag) text.append(element('span', 'tag', tag));
  hero.append(visual, text);
  content.append(hero);
}

function makeCards(items) {
  const grid = element('div', 'cards');
  for (const [title, value, detail] of items) {
    const card = element('div', 'panel card');
    card.append(element('div', 'card-title', title), element('div', 'card-value', value));
    if (detail) card.append(element('div', 'card-detail', detail));
    grid.append(card);
  }
  content.append(grid);
}

function makeList(title, items) {
  const list = element('div', 'panel list');
  list.append(element('div', 'list-heading', title));
  if (!items.length) {
    list.append(element('div', 'event', 'No upcoming events found.'));
  }
  for (const item of items) {
    const row = element('div', 'event');
    const description = element('div');
    description.append(element('div', 'event-name', item.name));
    if (item.detail) description.append(element('div', 'event-detail', item.detail));
    row.append(description, element('div', 'event-time', item.time || 'Time unavailable'));
    list.append(row);
  }
  content.append(list);
}

function locationText(data) {
  return `${data.location?.description || 'Your location'} · ${data.timezone || 'Timezone unavailable'}`;
}

function renderCurrent(data) {
  makeHero(phases[data.phase] || '🌙', 'CURRENT MOON', display(data.phase), locationText(data),
    data.is_supermoon ? '✦ Supermoon' : null);
  makeCards([
    ['ILLUMINATION', number(data.illumination, 1, '%'), 'of the Moon’s surface'],
    ['ABOVE THE HORIZON', data.is_visible ? 'Yes' : 'No', data.visibility],
    ['MOONRISE TODAY', display(data.today?.moonrise_formatted), 'Local time'],
    ['MOONSET TODAY', display(data.today?.moonset_formatted), 'Local time'],
    ['DISTANCE', number(data.distance?.kilometers, 0, ' km'), `${number(data.distance?.miles, 0, ' miles')} from Earth’s centre`],
    ['NEXT FULL MOON', display(data.next_full_moon?.date_formatted), data.next_full_moon?.days != null ? `In ${data.next_full_moon.days} days` : null],
    ['ALTITUDE', number(data.altitude, 1, '°'), 'Angle above or below the horizon'],
    ['AZIMUTH', number(data.azimuth, 1, '°'), 'Direction around the horizon'],
  ]);
}

function eventIcon(name) {
  for (const [phase, icon] of Object.entries(phases)) {
    if (name.includes(phase)) return icon;
  }
  if (name.includes('Moonrise')) return '↗';
  if (name.includes('Moonset')) return '↘';
  if (name.includes('Eclipse')) return '🌘';
  return '✦';
}

function renderNext(data) {
  makeHero('🔭', 'COMING UP', 'Upcoming events', locationText(data));
  makeList('THE NEXT EVENTS', (data.events || []).map(event => ({
    name: `${eventIcon(event.event || '')}  ${display(event.event)}`,
    detail: event.is_visible == null ? null : event.is_visible ? 'Above the horizon at this time' : 'Below the horizon at this time',
    time: event.local_time_formatted,
  })));
}

function renderDistance(data) {
  makeHero('🌕', 'EARTH TO MOON', number(data.current?.distance_km, 0, ' km'), locationText(data), 'Geocentric distance');
  makeCards([
    ['DISTANCE IN MILES', number(data.current?.distance_miles, 0, ' mi'), 'Earth-centre to Moon-centre'],
    ['EARTH RADII', number(data.current?.earth_radii, 2), 'Mean Earth radii'],
    ['NEXT PERIGEE', display(data.next_perigee?.local_time_formatted), data.next_perigee ? number(data.next_perigee.distance_km, 0, ' km · closest approach') : null],
    ['NEXT APOGEE', display(data.next_apogee?.local_time_formatted), data.next_apogee ? number(data.next_apogee.distance_km, 0, ' km · farthest point') : null],
  ]);
}

function renderEclipses(data) {
  makeHero('🌘', 'LOOKING AHEAD', 'Lunar eclipses', locationText(data), 'Over the next 730 days');
  makeList('UPCOMING ECLIPSES', (data.eclipses || []).map(eclipse => ({
    name: `🌘  ${display(eclipse.type)} lunar eclipse`,
    detail: eclipse.visible_from_location ? 'Above the horizon at maximum eclipse' : 'Below the horizon at maximum eclipse',
    time: eclipse.local_time_formatted,
  })));
}

function renderRss(xml, url) {
  const documentXml = new DOMParser().parseFromString(xml, 'application/xml');
  if (documentXml.querySelector('parsererror')) throw new Error('The API returned an invalid RSS feed.');
  const channel = documentXml.querySelector('channel');
  if (!channel) throw new Error('The API returned an invalid RSS feed.');
  const text = (parent, selector) => parent.querySelector(selector)?.textContent || '';
  makeHero('📡', 'FOLLOW ALONG', 'Lunar RSS feed', text(channel, 'title') || 'Your lunar events');
  const link = element('a', '', 'Open RSS feed ↗');
  link.href = url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  const linkBox = element('div', 'panel card');
  linkBox.style.marginTop = '14px';
  linkBox.append(link);
  content.append(linkBox);
  makeList('FEED ITEMS', Array.from(channel.querySelectorAll('item')).map(item => ({
    name: text(item, 'title'),
    time: text(item, 'pubDate'),
  })));
}

function updateLocationFields() {
  const isCity = form.elements['location-type'].value === 'city';
  document.querySelector('#city-fields').hidden = !isCity;
  document.querySelector('#coordinate-fields').hidden = isCity;
  const city = form.elements.city;
  city.disabled = !isCity;
  city.required = isCity;
  for (const name of ['lat', 'lon']) {
    form.elements[name].disabled = isCity;
    form.elements[name].required = !isCity;
  }
}

form.addEventListener('change', event => {
  if (event.target.name === 'location-type') updateLocationFields();
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  const endpoint = form.elements.endpoint.value;
  const url = new URL(`/api/v1/${endpoint}`, API_BASE);
  if (form.elements['location-type'].value === 'city') {
    const city = form.elements.city.value.trim();
    if (!city) {
      form.elements.city.setCustomValidity('Please enter a city.');
      form.elements.city.reportValidity();
      return;
    }
    url.searchParams.set('city', city);
  } else {
    url.searchParams.set('lat', form.elements.lat.value);
    url.searchParams.set('lon', form.elements.lon.value);
  }
  const timezone = form.elements.timezone.value.trim();
  if (timezone) url.searchParams.set('tz', timezone);

  submit.disabled = true;
  status.className = 'status';
  status.textContent = 'Consulting the sky… This can take a moment.';
  content.replaceChildren();
  empty.hidden = true;
  rawDetails.hidden = true;
  rawDetails.open = false;
  try {
    const response = await fetch(url);
    const body = await response.text();
    if (!response.ok) {
      let message = `The API returned HTTP ${response.status}.`;
      try { message = JSON.parse(body).error || message; } catch (_) { /* Keep the status message. */ }
      throw new Error(message);
    }
    if (endpoint === 'rss') {
      renderRss(body, url.href);
      rawOutput.textContent = body;
    } else {
      const data = JSON.parse(body);
      ({ current: renderCurrent, next: renderNext, distance: renderDistance, eclipses: renderEclipses })[endpoint](data);
      rawOutput.textContent = JSON.stringify(data, null, 2);
    }
    rawDetails.hidden = false;
    status.textContent = '';
  } catch (error) {
    content.replaceChildren();
    status.className = 'status error';
    status.textContent = error instanceof TypeError
      ? 'Could not reach the Moon Service. Check your connection and try again.'
      : error.message || 'Something went wrong. Please try again.';
  } finally {
    submit.disabled = false;
  }
});

form.elements.city.addEventListener('input', () => form.elements.city.setCustomValidity(''));
