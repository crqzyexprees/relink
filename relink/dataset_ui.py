"""Thin presentation of bounded samples and cached candidate pagination."""
import hashlib
import streamlit as st

from relink.workflow import public_link
from relink.providers.catalogs import CATALOGS


def repository_choices(key):
    return tuple(st.multiselect('Also search', list(CATALOGS), key=key,
        placeholder='Optional repositories',
        help='Find sends keywords, a filename or paper dataset names to selected public services. '
             'Each may return up to five leads per name. GitHub results may be code only.'))

SAMPLE_DISCLOSURE = ('Dataset searches send your query and public metadata to Google, plus an advertised CSV/TSV '
    'header and up to three rows when available. At most three files are sampled, 64 KiB each. '
    'Use nonconfidential data; samples do not verify the complete dataset.')


def render_assessment(assessment, *, key_prefix):
    if assessment is None: return
    st.caption('Dataset AI · ' + assessment.status.replace('_', ' ') + (' · ' + assessment.model if assessment.model else ''))
    st.text(assessment.detail)
    if assessment.status not in ('ranked', 'not_found'):
        st.info('Existing matching evidence remains available; AI relevance is unavailable for this search.')
    if assessment.retry_after: st.text('Retry-After: ' + assessment.retry_after)
    for warning in assessment.warnings: st.text(warning)
    samples = [p for p in assessment.previews if p.status != 'metadata_only']
    skipped = len(assessment.previews) - len(samples)
    if skipped: st.caption(f'{skipped} candidate(s) used metadata only; no supported advertised CSV/TSV file was sampled.')
    if samples:
        with st.expander('Inspect bounded dataset samples'):
            st.caption('Header and up to three rows, at most 64 KiB per file. These samples do not verify the full dataset.')
            for index, sample in enumerate(samples):
                st.text(sample.candidate_id)
                st.text(sample.status.replace('_', ' ') + ' · ' + sample.detail)
                st.text(sample.url)
                safe = public_link(sample.url)
                if safe: st.link_button('Open sampled source', safe, key=f'{key_prefix}_preview_{index}')
                st.caption(f'{sample.bytes_read} byte(s) read · {sample.retrieved_at}')
                if sample.headers: st.text('Columns: ' + ' · '.join(sample.headers))
                if sample.column_pages is not None:
                    st.caption('Column labels found in the paper, ignoring punctuation. Shared words alone cannot establish identity.')
                    for name, page in sample.column_pages.items():
                        st.text(name + (' · abstract' if not page else f' · page {page}'))
                    if not sample.column_pages:
                        st.text('No matching labels of three or more characters found.')
                if sample.rows:
                    columns = [f'{i + 1}. {name}' for i, name in enumerate(sample.headers)]
                    st.dataframe([dict(zip(columns, row)) for row in sample.rows], hide_index=True, width='stretch')


def render_options(discovery, *, key_prefix, render_candidate, snapshot_id=''):
    render_assessment(discovery.assessment, key_prefix=key_prefix)
    rows = discovery.candidates
    if not rows: return
    st.subheader('Best-ranked options')
    assessed = discovery.assessment and discovery.assessment.status == 'ranked'
    st.caption(f'{len(rows)} candidate(s). ' + ('Combined order preserves identity/conflict safeguards, then uses AI relevance. '
        'Evidence points and verification statuses are unchanged.' if assessed else
        'The highest relevance score appears first; equal scores are ties, not stronger recommendations.'))
    if len(rows) == 1:
        st.caption('Only one candidate was returned by the sources. This is the only available lead, '
                   'not a comparison winner. Archive availability supplies at most one closest capture.')
    signature = hashlib.sha256(repr((snapshot_id, tuple((r.candidate.doi, r.candidate.url, r.candidate.archived_url) for r in rows))).encode()).hexdigest()
    state = key_prefix + '_visible'
    if st.session_state.get(key_prefix + '_snapshot') != signature:
        st.session_state[key_prefix + '_snapshot'] = signature
        st.session_state[state] = 10
    visible = st.session_state.get(state, 10)
    if visible < len(rows) and st.button('Load more datasets · next 10', key=key_prefix + '_load_more'):
        st.session_state[state] = min(visible + 10, len(rows))
        st.rerun()
    st.caption(f'Showing {min(visible, len(rows))} of {len(rows)} returned candidates. Load more makes no new requests.')
    for index, row in enumerate(rows[:visible], 1): render_candidate(index, row, key_prefix)


def local_checksum(key):
    """File bytes and the independent reference stay in the browser."""
    element = 'checksum-' + hashlib.sha256(key.encode()).hexdigest()[:16]
    with st.expander('Compare a downloaded file with a published SHA-256'):
        st.caption('Use the checksum for this exact file and version from an independent source. '
                   'Up to 64 MiB, processed in your browser. This comparison does not change match status.')
        st.html("""<div id="CHECKSUM_ID">
          <label>Downloaded file <input type="file"></label><br>
          <label>Published SHA-256 <input type="text" autocomplete="off"></label>
          <button type="button">Compare</button>
          <output style="display:block;overflow-wrap:anywhere" aria-live="polite"></output>
        </div>
        <script>(() => {
          const root = document.getElementById('CHECKSUM_ID');
          const [file, reference] = root.querySelectorAll('input');
          const output = root.querySelector('output');
          const button = root.querySelector('button');
          root.oninput = () => { output.textContent = ''; };
          button.onclick = async () => {
            const data = file.files[0];
            const expected = reference.value.toLowerCase();
            if (!data || !data.size || data.size > 64 * 1024 * 1024) {
              output.textContent = 'Choose a nonempty file up to 64 MiB.';
              return;
            }
            if (!/^[a-f0-9]{64}$/.test(expected)) {
              output.textContent = 'Enter all 64 hexadecimal digits.';
              return;
            }
            file.disabled = reference.disabled = button.disabled = true;
            try {
              const digest = await crypto.subtle.digest('SHA-256', await data.arrayBuffer());
              const actual = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
              output.textContent = (actual === expected ? 'Checksums agree. ' : 'Checksums differ. ') + actual;
            } catch {
              output.textContent = 'Could not read or hash this file. Use HTTPS or localhost.';
            } finally {
              file.disabled = reference.disabled = button.disabled = false;
            }
          };
        })();</script>""".replace('CHECKSUM_ID', element), unsafe_allow_javascript=True)
