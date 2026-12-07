package com.octopmobile.app.ui.workbench

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import com.octopmobile.app.R
import com.octopmobile.app.data.db.TodayCardEntity
import java.io.File
import java.io.FileOutputStream

internal fun writeTodayCardShareImage(context: Context, bitmap: Bitmap): File {
    val directory = File(context.cacheDir, "today_shares").apply { mkdirs() }
    val file = File.createTempFile("today-card-", ".png", directory)
    val output = if (bitmap.config == Bitmap.Config.HARDWARE) {
        bitmap.copy(Bitmap.Config.ARGB_8888, false)
    } else {
        bitmap
    } ?: error("Unable to copy Today card image")
    try {
        FileOutputStream(file).use { stream ->
            check(output.compress(Bitmap.CompressFormat.PNG, 100, stream)) {
                "Unable to encode Today card image"
            }
        }
    } finally {
        if (output !== bitmap) output.recycle()
    }
    return file
}

internal fun shareTodayCardText(
    context: Context,
    card: TodayCardEntity,
    nowMillis: Long,
) {
    val send = Intent(Intent.ACTION_SEND).apply {
        type = "text/plain"
        putExtra(Intent.EXTRA_SUBJECT, card.title)
        putExtra(Intent.EXTRA_TEXT, todayCardShareText(card, nowMillis))
    }
    context.startActivity(
        Intent.createChooser(
            send,
            context.getString(R.string.today_card_share),
        ),
    )
}
