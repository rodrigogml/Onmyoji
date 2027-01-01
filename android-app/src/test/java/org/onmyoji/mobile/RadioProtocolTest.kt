package org.onmyoji.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class RadioProtocolTest {
    private val thread = "conversation_12345"
    private val note = "audio_note_012345"
    private val reply = "narration_1234567"
    private val source = "user_input_012345"

    @Test fun aDiscardedNoteVanishesWithoutLosingOlderPagesOrReappearingOnLateRefresh() {
        val old = VoiceClip(thread, note, true, 10, false, null, "old", 1)
        val gone = old.copy(attachment = "discard", messageId = source, sequence = 5)
        val new = old.copy(attachment = reply, mine = false, messageId = "new", sequence = 6)
        val latest = JSONObject().put("has_older", true).put("previous_cursor", 4)
        val previous = listOf(gone, old)
        assertEquals(listOf(new, old), VoiceClip.merge(previous, listOf(new), latest, emptySet()))
        assertEquals(listOf(new, old), VoiceClip.merge(previous, listOf(new, gone), latest, setOf(source)))
        val older = JSONObject().put("has_newer", true).put("next_cursor", 3)
        assertEquals(listOf(new, old), VoiceClip.merge(listOf(new), listOf(old), older, emptySet()))
    }

    @Test fun creationAndDeliveryUseDifferentFieldsAndStableKeys() {
        val draft = JSONObject().put("learning_mode", "isolated").put("model", "m")
            .put("title", "local").put("project_id", "project_123456789")
            .put("reasoning_effort", "medium").put("service_tier", "default")
            .put("specialist_id", "reviewer").put("specialist_project_id", "project_123456789")
            .put("work_id", "review").put("skill_ids", JSONArray().put("s"))
            .put("planning", true).put("reply_mode", "text").put("text", "rascunho")
        val turn = VoiceTurn(byteArrayOf(1, 2, 3))
        val create = turn.creation(draft)
        assertEquals("isolated", create.getString("learning_mode"))
        assertEquals("m", create.getString("model"))
        assertFalse(create.has("specialist_id") || create.has("title"))
        assertEquals(create.toString(), turn.creation(draft).toString())
        turn.attachment = note
        val message = turn.message(draft, "session")
        assertEquals("radio", message.getString("reply_mode"))
        assertFalse(message.has("model"))
        assertEquals("", message.getString("text"))
        assertEquals("reviewer", message.getString("specialist_id"))
        assertEquals("review", message.getString("work_id"))
        assertTrue(message.getBoolean("planning"))
        assertEquals(note, message.getJSONArray("voice_note_ids").getString(0))
        assertEquals(message.getJSONArray("voice_note_ids").toString(), message.getJSONArray("attachment_ids").toString())
        assertEquals(message.toString(), turn.message(draft, "session").toString())
        assertNotEquals(turn.uploadId, VoiceTurn(turn.wav).uploadId)
    }

    @Test fun onlyFinalRadioNarrationMayPlayAutomatically() {
        val files = JSONArray()
        for (id in listOf(note, reply)) files.put(JSONObject().put("id", id).put("media_type", "audio/wav"))
        val input = JSONObject().put("role", "assistant").put("created_at", 2.5)
            .put("text", "privado").put("attachments", files).put("reply_mode", "radio")
            .put("state", "completed").put("in_reply_to", source)
            .put("voice_state", "ready").put("narration_attachment_id", reply).put("narration_excerpt", true)
        val clips = VoiceClip.from(thread, input)
        assertNull(clips.first().responseTo)
        assertEquals(source, clips.last().responseTo)
        assertTrue(clips.last().excerpt)
        assertEquals(2500L, clips.last().time)
        assertFalse(clips.toString().contains("privado"))
        assertTrue(VoiceClip.from(thread, input.put("voice_state", "pending")).none { it.responseTo != null })
        assertTrue(VoiceClip.from(thread, input.put("voice_state", "ready").put("reply_mode", "audio"))
            .none { it.responseTo != null })
        assertTrue(VoiceClip.from(thread, input.put("intermediate", true)).isEmpty())
        val mine = VoiceClip.from(thread, input.put("role", "user").put("voice_note_ids", JSONArray().put(note)))
        assertEquals(note, mine.single().attachment)
        assertNull(mine.single().responseTo)
    }
}
